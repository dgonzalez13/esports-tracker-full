import json
from html import escape
from pathlib import Path
from datetime import datetime, timezone, timedelta
import sys
from zoneinfo import ZoneInfo


BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from current_streaks_v2 import (
    build_current_streaks_v2_payload,
    calculate_operational_snapshot,
)
from history_query import load_all_history, filter_by_time
from h2h_analysis import calculate_h2h_stats
from six_match_stats import calculate_six_match_stats, gap_band, GAP_LABELS, REPEAT_BANDS
from h2h_exclusions import load_h2h_exclusions, load_h2h_min_gap
from team_analysis import calculate_team_stats
from match_history import name_key
from current_streaks_v2 import _record_time
from fixture_schedule import load_schedule
from web_tracker.upcoming_matches import render_upcoming_matches, upcoming_fixtures
from web_tracker.draw_time_blocks import build_draw_time_blocks, render_draw_time_blocks
from web_tracker.player_indicators import decorate_player_names
from web_tracker.pair_series_schedule import pair_series_schedule, cancelled_pair_counts
from web_tracker.daily_pair_watch import daily_pair_sequences, next_pair_time, daily_pair_events, daily_watch_state
from web_tracker.eadriatic_inference import infer_eadriatic_pairs, load_starts, official_eadriatic_available
from web_tracker.bet_candidates import candidate, six_rating, repeat_candidate, first_win_window_candidate, candidate_fixtures, draw_candidate
from web_tracker.historical_pair_series import load_daily_pair_sequences, enrich_pair_stats
from selected_players import (
    bettable_player_keys, excluded_player_keys, is_operational_record,
    load_tracked_players,
)
DOCS_DIR = BASE / "docs"
GROUP_ANALYSIS_FILE = BASE / "group_analysis.json"
TRACKED_PLAYERS_FILE = BASE / "tracked_players.txt"

LEAGUES = {
    "GT": {
        "title": "GT League",
        "data_dir": BASE / "gt" / "data",
    },
    "EADRIATIC": {
        "title": "Eadriatic League",
        "data_dir": BASE / "eadriatic" / "data",
    },
}


def load_group_analysis():
    with open(GROUP_ANALYSIS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def latest_stats_file(folder):
    files = list(folder.glob("*player_stats.txt"))

    if not files:
        return None

    return max(files, key=lambda p: p.name[:8])


def load_daily_stats(txt_file):
    if txt_file is None:
        return []

    rows = []

    with open(txt_file, "r", encoding="utf-8") as f:
        in_table = False

        for line in f:
            if line.startswith("player"):
                in_table = True
                continue

            if not in_table:
                continue

            if not line.strip():
                break

            parts = line.split()

            if len(parts) < 7:
                continue

            rows.append({
                "player": parts[0],
                "W": int(parts[1]),
                "D": int(parts[2]),
                "L": int(parts[3]),
                "played": int(parts[4]),
                "stk": int(parts[5]),
                "seq": parts[6],
            })

    return sorted(rows, key=lambda row: row["played"], reverse=True)


def calculate_streaks(seq):
    if not seq:
        return 0, 0

    # Racha sin ganar
    stk_win = 0
    for c in reversed(seq):
        if c == "V":
            break
        stk_win += 1

    # Racha sin perder
    stk_lose = 0
    for c in reversed(seq):
        if c == "D":
            break
        stk_lose += 1

    return stk_win, stk_lose


def _daily_local_bounds(stats_file):
    if stats_file is None:
        return None
    try:
        start = datetime.strptime(stats_file.name[:8], "%Y%m%d").replace(
            tzinfo=ZoneInfo("Europe/Madrid")
        )
    except (ValueError, TypeError):
        return None
    from datetime import timedelta
    return start, start + timedelta(days=1)


def _event_local_time(event):
    raw = event.get("timestamp_utc") or event.get("timestamp")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(ZoneInfo("Europe/Madrid"))


def load_current_streaks(tracked_players=None, records=None):
    streaks = {}
    if tracked_players is None:
        tracked_players = load_tracked_players(TRACKED_PLAYERS_FILE)
    tracked_keys = bettable_player_keys(tracked_players)
    excluded_keys = excluded_player_keys(tracked_players)

    for league, config in LEAGUES.items():
        stats_file = latest_stats_file(config["data_dir"])
        stats = load_daily_stats(stats_file)

        rows = []

        for row in stats:
            if (league, name_key(row["player"])) in excluded_keys:
                continue
        
            stk_win, stk_lose = calculate_streaks(row["seq"])

            rows.append({
                "player": row["player"],
                "W": row["W"],
                "D": row["D"],
                "L": row["L"],
                "played": row["played"],
                "stk_win": stk_win,
                "stk_lose": stk_lose,
                "seq": row["seq"],
                "tracked": (league, name_key(row["player"])) in tracked_keys,
                "balance":
                    "🟢"
                    if (league, name_key(row["player"])) in tracked_keys
                    and row["W"] >= row["D"] + row["L"]
                    else
                    "🔴"
                    if (league, name_key(row["player"])) in tracked_keys
                    and row["L"] >= row["W"] + row["D"]
                    else
                    "",
            })

        # Rebuild tracked rows only for the local day represented by this TXT.
        # Without a reliable TXT date, preserve the original daily Legacy rows.
        bounds = _daily_local_bounds(stats_file)
        reconstructed = records is not None and bounds is not None
        if reconstructed:
            day_start, day_end = bounds
            operational = {}
            for event in records:
                if not is_operational_record(event, excluded_keys):
                    continue
                local_time = _event_local_time(event)
                if local_time is None or not day_start <= local_time < day_end:
                    continue
                identity = (str(event["league"]).strip().upper(), event["player_key"])
                if identity[0] != league or identity not in tracked_keys:
                    continue
                if event.get("result") not in {"V", "E", "D"}:
                    continue
                operational.setdefault(identity, []).append(event)
            rows = [row for row in rows if (league, name_key(row["player"])) not in tracked_keys]
            names = {
                (row["league"], row["player_key"]): row["player"]
                for row in tracked_players if row.get("tracked") and row.get("bettable", True)
            }
            for identity, events in operational.items():
                events.sort(key=lambda event: (
                    str(event.get("timestamp_utc") or event.get("timestamp") or ""),
                    str(event.get("match_id", "")), str(event.get("perspective_id", "")),
                ))
                seq = "".join(event["result"] for event in events)
                stk_win, stk_lose = calculate_streaks(seq)
                wins, draws, losses = seq.count("V"), seq.count("E"), seq.count("D")
                rows.append({
                    "player": names.get(identity, str(events[-1].get("player", ""))),
                    "W": wins, "D": draws, "L": losses, "played": len(seq),
                    "stk_win": stk_win, "stk_lose": stk_lose, "seq": seq,
                    "tracked": True,
                    "balance": "🟢" if wins >= draws + losses else (
                        "🔴" if losses >= wins + draws else ""
                    ),
                })
            rows.sort(key=lambda row: row["played"], reverse=True)

        streaks[league] = {
            "title": config["title"],
            "source": "match_history.jsonl (tracked daily) + " + stats_file.name
            if reconstructed else (stats_file.name if stats_file else ""),
            "scope_note": (
                "Tracked rows reconstructed for the TXT day in Europe/Madrid."
                if reconstructed else
                "Fallback: daily TXT retained because its date could not be determined."
            ),
            "rows": rows,
        }

    return streaks


def text(value):
    if value is None:
        return ""

    return escape(str(value))


def fmt_pct(value):
    if value in ("", None):
        return "-"

    return f"{float(value):.2f}%"


def fmt_score(value):
    if value in ("", None):
        return "-"

    return f"{float(value):.2f}"


def metric(label, value, hint=None):
    hint_html = f"<span>{text(hint)}</span>" if hint else ""

    return (
        '<div class="metric">'
        f'<strong>{text(value)}</strong>'
        f'<small>{text(label)}</small>'
        f"{hint_html}"
        "</div>"
    )


def render_page(data, current_streaks, current_streaks_v2=None, schedule=None):
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>eSports Group Dashboard</title>
{render_styles()}
</head>
<body>
<header class="page-header">
    <div>
        <p class="eyebrow">eSports Tracker</p>
        <h1>Group Analysis Dashboard</h1>
    </div>
    <div class="header-meta">
        <a class="badge" href="eadriatic-historico.html">Histórico y nombres EADRIATIC</a>
        <a class="badge" href="eadriatic.html">Recuperar EADRIATIC</a>
        {metadata_badge("EADRIATIC · Último inicio con resultado (Madrid)", data.get("last_eadriatic", "Sin datos"))}
        {metadata_badge("Schema", data.get("schema_version", "-"))}
        {metadata_badge("Generated", data.get("generated_at", "-"))}
    </div>
</header>
<main>
    {render_current_streaks_v2(current_streaks_v2 or {})}
    {render_upcoming_matches(schedule or {}, estimated_pairs=data.get('eadriatic_possible_pairs', []))}
    {render_eadriatic_possible_pairs(data)}
    {render_recent_group_h2h_dashboard(data)}
    {render_bet_candidates(data)}
    {render_underdog_matchups(data)}
    {render_first_win_followups(data)}
    {render_first_win_window_candidates(data)}
    <details class="dashboard-section match-panel dashboard-fold" id="draw-dashboard">
        <summary><h2>Empates</h2></summary>
        {render_draw_series_pairs(data)}
        {render_draw_candidates(data)}
        {render_draw_time_blocks(data.get("draw_time_blocks", {}))}
    </details>
    {render_team_statistics(data.get("team_stats", []))}
    {render_group_dashboard(data, current_streaks)}
</main>
<script>{(BASE / 'web_tracker' / 'player_name_alignment.js').read_text(encoding='utf-8')}</script>
</body>
</html>
"""
    return decorate_player_names(html, current_streaks_v2)


def render_styles():
    return """<style>
:root {
    color-scheme: light;
    --bg: #f6f7f9;
    --surface: #ffffff;
    --surface-soft: #f0f3f7;
    --ink: #111827;
    --muted: #5b6472;
    --line: #d7dde5;
    --accent: #14746f;
    --accent-soft: #e0f2ef;
    --warn: #9a3412;
    --warn-soft: #fff3e8;
    --good: #166534;
    --good-soft: #e8f7ee;
    --bad: #991b1b;
    --bad-soft: #feecec;
    --shadow: 0 18px 45px rgba(17, 24, 39, 0.08);
}

* {
    box-sizing: border-box;
}

body {
    margin: 0;
    background: var(--bg);
    color: var(--ink);
    font-family: Inter, Segoe UI, Arial, sans-serif;
    line-height: 1.4;
}

.page-header {
    display: flex;
    justify-content: space-between;
    gap: 24px;
    align-items: flex-end;
    padding: 32px clamp(18px, 4vw, 56px) 20px;
}

.eyebrow {
    margin: 0 0 6px;
    color: var(--accent);
    font-size: 12px;
    font-weight: 800;
    letter-spacing: 0;
    text-transform: uppercase;
}

h1, h2, h3 {
    margin: 0;
    letter-spacing: 0;
}

h1 {
    font-size: clamp(30px, 4vw, 52px);
    line-height: 1.02;
}

h2 {
    font-size: 22px;
}

h3 {
    font-size: 16px;
}

main {
    padding: 0 clamp(18px, 4vw, 56px) 48px;
}

.header-meta,
.badge-row,
.player-list,
.suggestion-grid,
.section-head,
.league-head {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
}

.header-meta {
    justify-content: flex-end;
}

.badge,
.chip {
    display: inline-flex;
    align-items: center;
    min-height: 28px;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: var(--surface);
    color: var(--muted);
    padding: 5px 10px;
    font-size: 12px;
    white-space: nowrap;
}

.badge {
    max-width: 100%;
    white-space: normal;
    overflow-wrap: anywhere;
}

.chip {
    color: var(--ink);
    background: var(--surface-soft);
    font-weight: 700;
}

.dashboard-section {
    margin-top: 24px;
}

.section-head {
    align-items: end;
    justify-content: space-between;
    margin-bottom: 14px;
}

.section-subtitle {
    margin: 4px 0 0;
    color: var(--muted);
    font-size: 13px;
}

.league-block {
    margin-top: 22px;
}

.league-head {
    align-items: center;
    justify-content: space-between;
    margin-bottom: 12px;
}

.cards-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 520px), 1fr));
    gap: 18px;
}

.group-card,
.streak-panel {
    border: 1px solid var(--line);
    border-radius: 8px;
    background: var(--surface);
    box-shadow: var(--shadow);
}

.group-card {
    overflow: hidden;
}

.card-header {
    padding: 18px;
    border-bottom: 1px solid var(--line);
    background: linear-gradient(180deg, #ffffff, #f7f9fb);
}

.card-title-row {
    display: flex;
    justify-content: space-between;
    align-items: start;
    gap: 12px;
    margin-bottom: 12px;
}

.league-pill {
    border-radius: 999px;
    background: var(--accent-soft);
    color: var(--accent);
    padding: 5px 10px;
    font-size: 12px;
    font-weight: 800;
    white-space: nowrap;
}

.metrics-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
    gap: 10px;
    padding: 16px 18px 4px;
}

.metric {
    min-height: 86px;
    border: 1px solid var(--line);
    border-radius: 8px;
    background: var(--surface-soft);
    padding: 12px;
}

.metric strong {
    display: block;
    font-size: 24px;
    line-height: 1;
}

.metric small,
.metric span {
    display: block;
    margin-top: 6px;
    color: var(--muted);
    font-size: 12px;
}

.card-section {
    padding: 16px 18px;
    border-top: 1px solid var(--line);
}

.suggestion-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 12px;
}

.suggestion {
    border: 1px solid var(--line);
    border-radius: 8px;
    padding: 14px;
}

.suggestion.back {
    background: var(--good-soft);
    border-color: #b7dfc5;
}

.suggestion.lay {
    background: var(--bad-soft);
    border-color: #efb4b4;
}

.suggestion-label {
    color: var(--muted);
    font-size: 12px;
    font-weight: 800;
    text-transform: uppercase;
}

.suggestion-player {
    margin-top: 4px;
    font-size: 22px;
    font-weight: 850;
}

.candidate-list {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    line-height: 1.8;
}
.candidate-level-1 { color: #12633b; background: #e0f6e8; }
.candidate-level-2 { color: #715300; background: #fff3c4; }
.candidate-level-3 { color: #8b350d; background: #ffe3ce; }
.candidate-level-4 { color: #6b21a8; background: #f3e8ff; }
.candidate-warning { font-weight: bold; }
.table-wrap {
    width: 100%;
    overflow-x: auto;
}

table {
    width: 100%;
    border-collapse: collapse;
    margin-top: 10px;
    font-size: 13px;
}

th,
td {
    border-bottom: 1px solid var(--line);
    padding: 8px 9px;
    text-align: center;
    vertical-align: top;
    white-space: nowrap;
}

th {
    color: var(--muted);
    background: var(--surface-soft);
    font-size: 11px;
    font-weight: 800;
    text-transform: uppercase;
}

.num {
    text-align: center;
    font-variant-numeric: tabular-nums;
}
table th.player-name, table td.player-name {
    text-align: left;
}

.seq {
    color: var(--muted);
    font-family: Consolas, ui-monospace, monospace;
    white-space: nowrap;
}

.rank-list {
    display: grid;
    gap: 8px;
    margin-top: 10px;
}

.rank-row {
    display: grid;
    grid-template-columns: 34px minmax(0, 1fr) auto;
    gap: 10px;
    align-items: center;
    border: 1px solid var(--line);
    border-radius: 8px;
    padding: 9px 10px;
    background: var(--surface);
}

.rank-pos {
    color: var(--muted);
    font-size: 12px;
    font-weight: 800;
}

.rank-name {
    min-width: 0;
    overflow-wrap: anywhere;
    font-weight: 750;
}

.rank-score {
    font-variant-numeric: tabular-nums;
    font-weight: 750;
}

.two-col {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
    gap: 14px;
}

.streak-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
    gap: 18px;
}

.streak-panel {
    padding: 16px;
    overflow: hidden;
}

.alert-panel {
    margin-bottom: 18px;
    border: 1px solid var(--line);
    border-radius: 8px;
    background: var(--surface);
    box-shadow: var(--shadow);
    padding: 16px;
    overflow: hidden;
}

.low-sample-row {
    background: var(--warn-soft);
}

.signal-badge,
.confidence-badge {
    display: inline-flex;
    align-items: center;
    border-radius: 999px;
    padding: 3px 8px;
    font-size: 11px;
    font-weight: 800;
    white-space: nowrap;
}

.signal-strong {
    background: var(--good-soft);
    color: var(--good);
}

.signal-watch {
    background: var(--warn-soft);
    color: var(--warn);
}

.confidence-high {
    background: var(--good-soft);
    color: var(--good);
}

.confidence-low {
    background: var(--warn-soft);
    color: var(--warn);
}

details {
    margin-top: 12px;
}

summary {
    cursor: pointer;
    color: var(--accent);
    font-weight: 800;
}

@media (max-width: 720px) {
    .page-header {
        display: block;
    }

    .header-meta {
        justify-content: flex-start;
        margin-top: 14px;
    }

    .cards-grid,
    .streak-grid {
        grid-template-columns: 1fr;
    }

    .card-title-row,
    .league-head,
    .section-head {
        align-items: start;
        flex-direction: column;
    }
}
.streak-group-shaded { background: #eef4f8; }
.recent-h2h-green td { background: #dcfce7; color: #14532d; }
#recent-group-h2h tr[hidden] { display: none; }
#team-statistics input, #team-statistics button { font: inherit; padding: 5px 8px; }
#team-statistics input[type="number"] { width: 76px; }
#team-stats-summary { font-weight: 700; font-variant-numeric: tabular-nums; }
#underdog-matchups td:nth-child(7) { white-space: normal; min-width: 260px; max-width: 540px; }
.upcoming-filters { display: flex; flex-wrap: wrap; gap: 8px 12px; font-size: 12px; }
.upcoming-filters label { display: flex; align-items: center; gap: 5px; }
.upcoming-filters select { font: inherit; padding: 5px 8px; max-width: 100%; border: 1px solid var(--line); border-radius: 6px; background: var(--surface); color: var(--ink); }
#recent-group-h2h > .table-wrap table, #active-repeat-matches > .table-wrap table,
#first-win-followups > .table-wrap table {
    width: 100%; min-width: 0; table-layout: fixed; font-size: 12px;
}
#recent-group-h2h > .table-wrap th, #recent-group-h2h > .table-wrap td,
#active-repeat-matches > .table-wrap th, #active-repeat-matches > .table-wrap td,
#first-win-followups > .table-wrap th, #first-win-followups > .table-wrap td {
    padding: 6px 4px; white-space: normal; overflow-wrap: anywhere;
}
#recent-group-h2h > .table-wrap abbr, #active-repeat-matches > .table-wrap abbr,
#first-win-followups > .table-wrap abbr {
    text-decoration: none; cursor: help;
}
#upcoming-status { margin: 6px 0; font-size: 12px; }
.match-panel.upcoming-panel > summary { justify-content: flex-start; }
.upcoming-panel > summary h2 { margin: 0; font-size: 16px; color: inherit; }
.upcoming-table { width: 100%; min-width: 0; table-layout: fixed; }
.upcoming-time-col { width: 60px; }
.upcoming-league-col { width: 98px; }
.upcoming-table th, .upcoming-table td { padding: 5px 9px; white-space: normal; overflow-wrap: anywhere; }
.upcoming-match[hidden] { display: none; }
.upcoming-match time { white-space: nowrap; font-variant-numeric: tabular-nums; }
.upcoming-vs { color: var(--muted); }
.player-result { margin: 0; }
.player-result > summary {
    color: inherit;
    font-weight: inherit;
    text-decoration: underline dotted;
    text-underline-offset: 4px;
    list-style: none;
}
.player-result > summary::-webkit-details-marker { display: none; }
.player-result > summary:focus-visible { outline: 2px solid var(--accent); }
.player-result-note { display: none; white-space: normal; font-size: 12px; color: var(--muted); padding-top: 6px; }
.player-result[open] .player-result-note { display: block; }
@media (hover: hover) and (pointer: fine) {
    .player-result:hover .player-result-note { display: block; }
}

.match-panel {
    margin-bottom: 10px;
    border: 1px solid var(--line);
    border-radius: 8px;
    background: var(--surface);
    box-shadow: var(--shadow);
    overflow: hidden;
}

.dashboard-fold[open] {
    padding: 0 14px 14px;
}
.dashboard-fold[open] > summary {
    margin: 0 -14px 14px;
    border-bottom: 1px solid var(--line);
}
.match-panel.dashboard-fold > summary {
    justify-content: flex-start;
    flex-wrap: nowrap;
}
.dashboard-fold > summary h2 {
    margin: 0;
    font-size: clamp(16px, 2vw, 20px);
}
.group-h2h > h3 {
    color: var(--accent);
    margin: 0 0 10px;
}
.group-h2h > details {
    border-top: 1px solid var(--line);
    padding: 8px 0;
}
.group-stats > summary {
    padding: 14px 18px;
    background: var(--accent-soft);
    color: var(--accent);
}
.match-panel > summary {
    cursor: pointer;
    list-style: none;
    padding: 13px 15px;
    font-weight: 800;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    background: #ffffff;
    color: #065f5b;
}

.match-panel > summary:hover {
    background: #f0fdfa;
}

.match-panel > summary:focus-visible {
    outline: 3px solid #0f766e;
    outline-offset: -3px;
}

.match-panel > summary::-webkit-details-marker {
    display: none;
}

.match-panel > summary::before {
    content: "▶";
    margin-right: 8px;
    color: var(--muted);
    font-size: 11px;
}

.match-panel[open] > summary::before {
    content: "▼";
}

.match-panel-body {
    padding: 0 15px 15px;
    border-top: 1px solid var(--line);
}
.match-panel > summary .badge {
    background: #ffffff;
    border-color: #cbd5e1;
    color: #374151;
    white-space: normal;
    overflow-wrap: anywhere;
    max-width: 100%;
    min-width: 0;
}

.match-panel > summary > span {
    min-width: 0;
    max-width: 100%;
    overflow-wrap: anywhere;
}

@media (max-width: 600px) {
    .match-panel > summary .badge-row {
        flex-basis: 100%;
    }
}

</style>"""


def metadata_badge(label, value):
    return f'<span class="badge">{text(label)}: {text(value)}</span>'


def current_run_lengths(row):
    sequence = row.get("sequence", row.get("last_24", ""))
    return len(sequence.rsplit("V", 1)[-1]), len(sequence.rsplit("D", 1)[-1])


def render_long_current_runs(payload):
    candidates = []
    for league in ("GT", "EADRIATIC"):
        for row in payload.get("leagues", {}).get(league, []):
            without_win, without_loss = current_run_lengths(row)
            longest = max(without_win, without_loss)
            if longest >= 5:
                candidates.append((longest, row.get("player", ""), league, without_win, without_loss))
    candidates.sort(key=lambda item: (-item[0], item[1].casefold(), item[2]))
    body = render_table(
        ["PLAYER", "LIGA", "SIN GANAR", "SIN PERDER"],
        [[player, league, without_win, without_loss]
         for _, player, league, without_win, without_loss in candidates],
        numeric_columns={2, 3},
    ) if candidates else '<p class="section-subtitle">No hay jugadores con rachas de al menos 5 partidos.</p>'
    return (
        '<section class="dashboard-section">'
        '<div class="section-head"><div><h2>Rachas actuales de 5 o más partidos</h2>'
        '<p class="section-subtitle">Sin ganar o sin perder, con los partidos de Current Streaks. '
        'Ordenados de mayor a menor por la racha más larga.</p></div></div>'
        f'{body}</section>'
    )


def render_session_streak_panel(league, rows):
    table_rows = []
    cell_notes = {}
    for row in rows:
        player = f'{row.get("balance", "")} {row.get("player", "")}'.strip()
        last_result = _event_local_time({"timestamp_utc": row.get("last_result_timestamp")})
        cell_notes[(len(table_rows), 0)] = (
            f'Último resultado contabilizado: {last_result:%d/%m/%Y %H:%M} (Madrid)'
            if last_result else 'Hora del último resultado no disponible'
        )
        without_win, without_loss = current_run_lengths(row)
        table_rows.append([
            player, f'{row.get("wins", 0)} ({row.get("win_pct", 0):.2f}%)',
            row.get("draws", 0), f'{row.get("losses", 0)} ({row.get("loss_pct", 0):.2f}%)',
            row.get("played", 0),
            row.get("last_24", ""), without_win, without_loss,
        ])
    body = render_table(
        ["PLAYER", "W", "D", "L", "PLAYED", "LAST 24", "SG", "SP"],
        table_rows, numeric_columns={1, 2, 3, 4, 6, 7}, seq_columns={5},
        header_titles={6: "Sin ganar", 7: "Sin perder"},
        cell_notes=cell_notes,
        row_classes=["streak-group-shaded" if int(row.get("group_index", 0)) % 2 == 0 else "" for row in rows],
    )
    return (
        f'<article class="streak-panel" data-league="{text(league)}"><div class="league-head">'
        f'<h3>{text(LEAGUES.get(league, {}).get("title", league))}</h3>'
        f'{metadata_badge("Visible players", len(rows))}</div>{body}'
        '<p class="section-subtitle">Shading identifies players belonging to the same tracked group.</p></article>'
    )


def render_current_streaks_v2(payload):
    leagues = payload.get("leagues", {})
    panels = [
        render_session_streak_panel(league, leagues.get(league, []))
        for league in ("GT", "EADRIATIC")
    ]
    return (
        '<section class="dashboard-section">'
        '<div class="section-head"><div><h2>Current Streaks — Last 8 Hours</h2>'
        '<p class="section-subtitle">All valid normalized matches in the operational window.</p>'
        '<p class="section-subtitle">Pasa el cursor o toca el nombre para ver la fecha y hora del último resultado (Madrid).</p>'
        '<p class="section-subtitle">SG: Sin ganar · SP: Sin perder.</p>'
        '</div><div class="badge-row">'
        f'{metadata_badge("Window", f"{payload.get("operational_window_hours", 8)} hours")}'
        f'{metadata_badge("Source", "match_history.jsonl")}'
        f'{metadata_badge("Minimum matches for automatic selection", 5)}'
        f'{metadata_badge("Indicator threshold", "50%")}'
        '</div></div><div class="streak-grid">'
        f'{"".join(panels)}</div></section>'
    )


def build_current_status_lookup(current_streaks):
    lookup = {}

    for league, payload in current_streaks.items():
        for row in payload.get("rows", []):
            lookup[(league, row["player"].strip().lower())] = row.get("balance", "")

    return lookup


def render_group_dashboard(data, current_streaks):
    leagues = data.get("leagues", {})
    status_lookup = build_current_status_lookup(current_streaks)
    sections = []

    for league, payload in leagues.items():
        sections.append(render_league_groups(league, payload, status_lookup))

    return (
        '<section class="dashboard-section">'
        '<div class="section-head">'
        "<div>"
        "<h2>Group Analysis</h2>"
        '<p class="section-subtitle">Historical group statistics and head-to-head results from the last 8 hours.</p>'
        "</div>"
        f'{metadata_badge("Generated", data.get("generated_at", "-"))}'
        "</div>"
        + "".join(sections)
        + "</section>"
    )


def render_league_groups(league, payload, status_lookup):
    cards = [
        render_group_card(league, payload, group)
        for group in payload.get("groups", [])
    ]

    return (
        f'<div class="league-block" data-league="{text(league)}">'
        '<div class="league-head">'
        f"<h2>{text(LEAGUES.get(league, {}).get('title', league))}</h2>"
        '<div class="badge-row">'
        f'{metadata_badge("Files", payload.get("files_count", "-"))}'
        f'{metadata_badge("From", payload.get("data_from", "-"))}'
        f'{metadata_badge("To", payload.get("data_to", "-"))}'
        "</div>"
        "</div>"
        + f'<div class="cards-grid">{"".join(cards)}</div>'
        "</div>"
    )



def player_with_status(league, player, status_lookup):
    player_name = str(player or "")
    status = status_lookup.get((league, player_name.strip().lower()), "")

    if status:
        return f"{status} {player_name}"

    return player_name


def render_h2h_alerts(league, alerts, status_lookup):
    if not alerts:
        return ""

    html = []

    html.append('<div class="alert-panel">')
    html.append("<h3>H2H Betting Alerts</h3>")
    html.append(
        '<p class="section-subtitle">'
        "Matchups above the configured H2H threshold. "
        "Rows with low sample size are highlighted."
        "</p>"
    )

    html.append('<div class="table-wrap"><table>')
    html.append(
        "<thead><tr>"
        "<th>Player</th><th>Rival</th>"
        "<th>W</th><th>D</th><th>L</th><th>Matches</th>"
        "<th>Win %</th><th>Last 20</th><th>Win % L20</th>"
        "<th>Trend</th><th>Signal</th><th>Sample</th>"
        "</tr></thead><tbody>"
    )

    for alert in alerts:
        confidence = alert.get("confidence", "")
        signal = alert.get("signal", "")
        recent_status = alert.get("recent_sample_status")
        is_low_sample = (
            recent_status == "LOW_SAMPLE"
            if recent_status is not None
            else alert.get("low_sample", confidence == "LOW SAMPLE")
        )

        row_class = ' class="low-sample-row"' if is_low_sample else ""

        signal_class = (
            "signal-strong"
            if signal == "STRONG"
            else "signal-watch"
        )

        signal_label = (
            "🟢 STRONG"
            if signal == "STRONG"
            else "🟡 WATCH"
        )

        recent_available = alert.get("recent_available", 0)
        recent_window = alert.get("recent_window", 20)
        has_recent = bool(recent_available)
        recent_sequence = alert.get("recent_sequence", "") if has_recent else "—"
        recent_pct = fmt_pct(alert.get("recent_win_pct")) if has_recent else "—"
        trend = alert.get("recent_trend") if has_recent else None
        delta = alert.get("recent_win_pct_delta", 0.0)
        trend_symbols = {"UP": "↑", "STABLE": "→", "DOWN": "↓"}
        trend_label = (
            f"{trend_symbols[trend]} {float(delta):+.2f}"
            if trend in trend_symbols
            else "—"
        )
        if not has_recent:
            sample_label = "—"
        elif alert.get("recent_window_complete", recent_available >= recent_window):
            sample_label = f"{recent_available}/{recent_window}"
        else:
            sample_label = f"{recent_available}/{recent_window} · LOW"

        html.append(f"<tr{row_class}>")
        html.append(f"<td>{text(player_with_status(league, alert.get('player', ''), status_lookup))}</td>")
        html.append(f"<td>{text(player_with_status(league, alert.get('rival', ''), status_lookup))}</td>")
        html.append(f'<td class="num">{text(alert.get("W", ""))}</td>')
        html.append(f'<td class="num">{text(alert.get("D", ""))}</td>')
        html.append(f'<td class="num">{text(alert.get("L", ""))}</td>')
        html.append(f'<td class="num">{text(alert.get("matches", ""))}</td>')
        html.append(f'<td class="num">{text(fmt_pct(alert.get("win_pct")))}</td>')

        html.append(f'<td class="seq">{text(recent_sequence)}</td>')
        html.append(f'<td class="num">{text(recent_pct)}</td>')
        html.append(f'<td>{text(trend_label)}</td>')

        html.append(
            '<td>'
            f'<span class="signal-badge {signal_class}">'
            f"{text(signal_label)}"
            "</span>"
            "</td>"
        )
        html.append(
            '<td>'
            '<span class="confidence-badge">'
            f"{text(sample_label)}"
            "</span>"
            "</td>"
        )
        html.append("</tr>")

    html.append("</tbody></table></div>")
    html.append("</div>")

    return "".join(html)

def render_group_card(league, league_payload, group):
    return (
        f'<article class="group-card" id="{text(league.lower())}-{text(group.get("group_id", ""))}">'
        + render_group_header(league, league_payload, group)
        + '<div class="card-section group-h2h">'
        + render_head_to_head(group)
        + '</div>'
        + ('<div class="card-section group-h2h">' + render_recent_group_h2h(group) + '</div>'
           if group.get("recent_h2h") is not None else '')
        + '<details class="group-stats"><summary>Estadísticas y análisis del grupo</summary>'
        + render_group_metrics(group)
        + render_betting(group)
        + '<div class="card-section two-col">'
        + render_power_ranking(group)
        + render_dominance(group)
        + "</div>"
        + '<div class="card-section">'
        + render_h2h_ranking(group)
        + "</div>"
        + '<div class="card-section">'
        + render_totals("Exact Matches 5/5", group.get("totals_5", []))
        + render_totals("Matches >= 4/5", group.get("totals_4", []))
        + "</div>"
        + render_extra_details(group)
        + "</details>"
        + "</article>"
    )


def render_group_header(league, league_payload, group):
    players = "".join(
        f'<span class="chip">{text(player)}</span>'
        for player in group.get("target", [])
    )

    return (
        '<div class="card-header">'
        '<div class="card-title-row">'
        "<div>"
        f'<p class="eyebrow">{text(group.get("group_id", ""))}</p>'
        f'<h3>{text(group.get("label", ""))}</h3>'
        "</div>"
        f'<span class="league-pill">{text(league)}</span>'
        "</div>"
        f'<div class="player-list">{players}</div>'
        '<div class="badge-row" style="margin-top: 12px">'
        f'{metadata_badge("Range", f"{league_payload.get("data_from", "-")} - {league_payload.get("data_to", "-")}")}'
        f'{metadata_badge("Files", league_payload.get("files_count", "-"))}'
        "</div>"
        "</div>"
    )


def render_group_metrics(group):
    return (
        '<div class="metrics-grid">'
        + metric("Exact Matches 5/5", group.get("coincidencias_5", 0))
        + metric("Matches >= 4/5", group.get("coincidencias_4", 0))
        + metric("Power Leader", first_name(group.get("power_ranking", [])))
        + metric("H2H Leader", first_name(group.get("h2h_ranking", [])))
        + "</div>"
    )


def first_name(rows):
    if not rows:
        return "-"

    return rows[0].get("player", "-")


def render_betting(group):
    betting = group.get("betting", {})
    back = betting.get("back", {})
    lay = betting.get("lay", {})

    return (
        '<div class="card-section">'
        "<h3>Betting Suggestion</h3>"
        '<div class="suggestion-grid" style="margin-top: 10px">'
        + render_suggestion("BACK", "back", back, "best_matchup_details")
        + render_suggestion("LAY", "lay", lay, "worst_matchup_details")
        + "</div>"
        "</div>"
    )


def render_suggestion(label, css_class, data, matchups_key):
    matchups = data.get(matchups_key, [])

    return (
        f'<div class="suggestion {css_class}">'
        f'<div class="suggestion-label">{text(label)}</div>'
        f'<div class="suggestion-player">{text(data.get("player", "-"))}</div>'
        '<div class="badge-row" style="margin-top: 8px">'
        f'{metadata_badge("Score", fmt_score(data.get("score")))}'
        f'{metadata_badge("Matches", data.get("matches", "-"))}'
        "</div>"
        + render_matchup_table(matchups)
        + "</div>"
    )


def render_matchup_table(rows):
    table_rows = [
        [
            row["rival"],
            row["W"],
            row["D"],
            row["L"],
            row["matches"],
            fmt_pct(row["win_pct"]),
            fmt_pct(row["draw_pct"]),
            fmt_pct(row["loss_pct"]),
        ]
        for row in rows
    ]

    return render_table(
        ["Rival", "W", "D", "L", "Matches", "W%", "D%", "L%"],
        table_rows,
        numeric_columns={1, 2, 3, 4, 5, 6, 7},
    )


def render_power_ranking(group):
    rows = [
        {
            "position": row["position"],
            "name": row["player"],
            "score": fmt_score(row["score"]),
        }
        for row in group.get("power_ranking", [])
    ]

    return render_rank_list("Power Ranking", rows)


def render_dominance(group):
    rows = [
        {
            "position": "",
            "name": row["player"],
            "score": f'{row["wins"]}/{row["rivals"]}',
        }
        for row in group.get("dominance", [])
    ]

    return render_rank_list("Dominance", rows)


def render_rank_list(title, rows):
    items = []

    for row in rows:
        items.append(
            '<div class="rank-row">'
            f'<span class="rank-pos">{text(row["position"])}</span>'
            f'<span class="rank-name">{text(row["name"])}</span>'
            f'<span class="rank-score">{text(row["score"])}</span>'
            "</div>"
        )

    return (
        "<div>"
        f"<h3>{text(title)}</h3>"
        f'<div class="rank-list">{"".join(items)}</div>'
        "</div>"
    )


def render_h2h_ranking(group):
    rows = [
        [
            row["player"],
            fmt_pct(row["score"]),
            row["matches"],
            fmt_score(row["weighted_score"]),
        ]
        for row in group.get("h2h_ranking", [])
    ]

    return (
        "<h3>H2H Ranking</h3>"
        + render_table(
            ["Player", "Score", "Matches", "Weighted"],
            rows,
            numeric_columns={1, 2, 3},
        )
    )


def render_totals(title, rows):
    table_rows = [
        [
            row["player"],
            row["W"],
            row["D"],
            row["L"],
            fmt_pct(row["win_pct"]),
            fmt_pct(row.get("loss_pct")),
        ]
        for row in rows
    ]

    if not table_rows:
        body = '<p class="section-subtitle">No rows for this group.</p>'
    else:
        body = render_table(
            ["Player", "W", "D", "L", "W%", "L%"],
            table_rows,
            numeric_columns={1, 2, 3, 4, 5},
        )

    return f"<h3>{text(title)}</h3>{body}"


def render_head_to_head(group):
    blocks = []

    for player_block in group.get("h2h_matrix", []):
        rows = [
            [
                rival["rival"],
                rival["W"],
                rival["D"],
                rival["L"],
                rival["matches"],
                fmt_pct(rival["win_pct"]),
                fmt_pct(rival["draw_pct"]),
                fmt_pct(rival["loss_pct"]),
            ]
            for rival in player_block.get("rivals", [])
        ]

        blocks.append(
            "<details>"
            f'<summary>{text(player_block.get("player", ""))}</summary>'
            + render_table(
                ["Rival", "W", "D", "L", "Matches", "W%", "D%", "L%"],
                rows,
                numeric_columns={1, 2, 3, 4, 5, 6, 7},
            )
            + "</details>"
        )

    return "<h3>Head to Head</h3>" + "".join(blocks)


def build_last20_lookup(records, reference_time, exclusive=False):
    pairs, seen = {}, set()
    for row in records:
        stamp = _record_time(row)
        if (stamp is None or stamp > reference_time or (exclusive and stamp == reference_time)
                or row.get('result') not in {'V', 'E', 'D'}):
            continue
        key = (row['league'], row['player_key'], row['rival_key'])
        identity = (*key, row.get('match_id') or stamp)
        if identity in seen:
            continue
        seen.add(identity)
        pairs.setdefault(key, []).append((stamp, str(row.get('match_id', '')), row['result']))
    result = {}
    for key, matches in pairs.items():
        window = sorted(matches)[-20:]
        wins = sum(row[2] == 'V' for row in window)
        losses = sum(row[2] == 'D' for row in window)
        result[key] = {'available': len(window), 'win_pct': wins * 5 if len(window) == 20 else None,
                       'gap': (wins - losses) * 5 if len(window) == 20 else None}
    return result


def last20_cells(stats):
    return [fmt_pct(stats['win_pct']), f'{stats["gap"]:+.2f}'] if stats.get('available') == 20 else ['—', '—']


def attach_recent_group_h2h(data, records, reference_time, schedule=None, daily_sequences=None, estimated_starts=None):
    """Use the same bounded eight-hour window as the operational dashboard."""
    records = list(records)
    day_events = daily_pair_events(records, schedule, reference_time)
    day_sequences = {key: ''.join(e['result'] for e in events if e['result']) for key, events in day_events.items()}
    data['daily_pair_watch_reference'] = reference_time.isoformat()
    data['daily_pair_watch_date'] = reference_time.astimezone(ZoneInfo('Europe/Madrid')).date().isoformat()
    current_sequences, pair_fixtures = pair_series_schedule(records, schedule, reference_time)
    official_available = official_eadriatic_available(schedule, reference_time)
    data['eadriatic_calendar_available'] = official_available
    cancellations = cancelled_pair_counts(schedule, reference_time)
    start = reference_time - timedelta(hours=8)
    recent = filter_by_time(records, start=start, end=reference_time)
    history = filter_by_time(records, end=reference_time)
    form_players = {(row.get('league'), row.get('player_key')): {
        'league': row.get('league'), 'player_key': row.get('player_key'),
        'player': row.get('player'), 'tracked': True, 'bettable': True}
        for row in recent if row.get('result') in {'V', 'E', 'D'}}
    data['candidate_form'] = calculate_operational_snapshot(
        recent, form_players.values(), reference_time=reference_time,
        excluded_keys={tuple(key) for key in data.get('excluded_player_keys', [])})
    last20 = build_last20_lookup(history, reference_time)
    prior20 = build_last20_lookup(history, start, exclusive=True)
    next_matches = {}
    for fixture in upcoming_fixtures(schedule or {}, reference_time):
        key = (fixture["league"], tuple(sorted((name_key(fixture["player"]), name_key(fixture["rival"])))))
        next_matches.setdefault(key, fixture["timestamp"])
    started_matches = {}
    finished_ids = {(row.get("league"), row.get("match_id")) for row in records
                    if row.get("result") in {"V", "E", "D"}}
    sources = (schedule or {}).get("sources", {})
    finished_ids.update((league, row.get("match_id")) for league, source in sources.items()
                        for row in source.get("records", [])
                        if row.get("result") in {"V", "E", "D"} or row.get("fixture_status") == "finished")
    for league, source in sources.items():
        for fixture in filter_by_time(source.get("records", []), start=start, end=reference_time):
            if (fixture.get("result") or fixture.get("fixture_status") not in {"scheduled", "unknown"}
                    or (league, fixture.get("match_id")) in finished_ids):
                continue
            if not fixture.get("player") or not fixture.get("rival"):
                continue
            stamp = datetime.fromisoformat(fixture["timestamp_utc"].replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            key = (league, tuple(sorted((name_key(fixture["player"]), name_key(fixture["rival"])))))
            if key not in started_matches or stamp > started_matches[key]:
                started_matches[key] = stamp
    player_records = {}
    for record in new_statistics_records(records, set(tuple(k) for k in data.get("excluded_player_keys", []))):
        player_records.setdefault((record.get("league"), record.get("player_key")), []).append(record)
    pair_stats = {}
    def matchup(player, rival, league, historical_lookup):
        row = calculate_h2h_stats(recent, player, rival, league=league)
        identity = (league, name_key(player), name_key(rival))
        row['calendarless_allowed'] = league == 'EADRIATIC' and not official_available
        row['daily_pair_sequence'] = day_sequences.get(identity, '')
        row['daily_pair_events'] = day_events.get(identity, [])
        row['current_pair_sequence'] = current_sequences.get(identity, '')
        row['pair_fixtures'] = pair_fixtures.get((league, tuple(sorted(identity[1:]))), [])
        row['pair_cancelled'] = cancellations.get((league, tuple(sorted(identity[1:]))), 0)
        if identity not in pair_stats:
            pair_stats[identity] = calculate_six_match_stats(
                player_records.get(identity[:2], []), reference_time, pair=identity)
            pair_stats[identity] = enrich_pair_stats(
                pair_stats[identity], player_records.get(identity[:2], []), reference_time,
                identity, (daily_sequences or {}).get(identity, {}))
        row['pair_stats'] = pair_stats[identity]
        row['last20'] = last20.get(identity, {})
        row['prior20'] = prior20.get(identity, {})
        historical = historical_lookup.get((name_key(player), name_key(rival)))
        if historical is not None:
            row["historical_win_pct"] = historical["win_pct"]
            row["historical_played"] = historical["matches"]
            row["historical_wins"] = historical["W"]
            row["historical_losses"] = historical["L"]
        else:
            total = calculate_h2h_stats(history, player, rival, league=league)
            row["historical_win_pct"] = total["win_pct"]
            row["historical_played"] = total["played"]
            row["historical_wins"] = total["wins"]
            row["historical_losses"] = total["losses"]
        key = (league, tuple(sorted((name_key(player), name_key(rival)))))
        kickoff = started_matches.get(key) or next_matches.get(key)
        row["next_match"] = kickoff.isoformat() if kickoff else None
        row["match_started"] = key in started_matches
        return row

    for league, payload in data.get("leagues", {}).items():
        for group in payload.get("groups", []):
            players = group.get("target", [])
            historical_lookup = {
                (name_key(player["player"]), name_key(rival["rival"])): rival
                for player in group.get("h2h_matrix", []) for rival in player.get("rivals", [])
            }
            group["recent_h2h"] = {
                "minimum_gap": data.get("h2h_min_gap", -10),
                "start": start.isoformat(), "end": reference_time.isoformat(),
                "players": [
                    {"player": player, "rivals": [
                        matchup(player, rival, league, historical_lookup)
                        for rival in players if name_key(rival) != name_key(player)
                    ]}
                    for player in players
                ],
            }

    # Keep detected pairs separate from the user's configured groups.
    active = {key for league, key in data.get('bettable_keys', []) if league == 'EADRIATIC'}
    inferred = []
    if active and not official_available:
        eligible = [
            row for row in recent if row.get('league') == 'EADRIATIC'
            and row.get('player_key') in active and row.get('rival_key') in active
        ]
        inferred = infer_eadriatic_pairs(
            new_statistics_records(eligible, {tuple(k) for k in data.get('excluded_player_keys', [])}),
            reference_time, pair_fixtures, load_starts() if estimated_starts is None else estimated_starts)
    data['eadriatic_possible_pairs'] = inferred
    supplemental = []
    known_rows = {
        (name_key(player['player']), name_key(row['rival'])): row
        for group in data.get('leagues', {}).get('EADRIATIC', {}).get('groups', [])
        for player in group.get('recent_h2h', {}).get('players', [])
        for row in player.get('rivals', [])
    }
    for pair in inferred:
        for a, b in ((pair['player'], pair['rival']), (pair['rival'], pair['player'])):
            existing = known_rows.get((name_key(a), name_key(b)))
            if existing is not None:
                existing['inferred_pair'] = pair
                continue
            row = matchup(a, b, 'EADRIATIC', {})
            row['inferred_pair'] = pair
            supplemental.append({'player': a, 'rivals': [row]})
    data['inferred_eadriatic_players'] = supplemental
    if supplemental:
        data.setdefault('leagues', {}).setdefault('EADRIATIC', {'groups': []})


def candidate_groups(data, league, payload):
    groups = list(payload.get('groups', []))
    if league == 'EADRIATIC':
        groups.append({'recent_h2h': {'players': data.get('inferred_eadriatic_players', [])}})
    return groups


def render_draw_series_pairs(data):
    excluded = {tuple(item) for item in data.get('h2h_exclusions', [])}
    selected = {}
    for league, payload in data.get('leagues', {}).items():
        for group in candidate_groups(data, league, payload):
            for player in group.get('recent_h2h', {}).get('players', []):
                for rival in player.get('rivals', []):
                    a, b = player['player'], rival['rival']
                    if (not new_table_pair_allowed(data, league, a, b)
                            or (league, name_key(a), name_key(b)) in excluded
                            or (league, name_key(b), name_key(a)) in excluded):
                        continue
                    stats = rival.get('pair_stats', {})
                    total, draws = stats.get('complete_series', 0), stats.get('draw_series', 0)
                    if not total or not 0 <= draws <= total or draws * 100 <= total * 80:
                        continue
                    sequence = rival.get('current_pair_sequence', rival.get('sequence', ''))
                    effective_total = max(0, 6 - rival.get('pair_cancelled', 0))
                    remaining = effective_total - len(sequence)
                    if 'E' in sequence or remaining <= 0:
                        continue
                    fixtures = candidate_fixtures(rival, league, remaining)
                    hours = []
                    for fixture in fixtures:
                        stamp = datetime.fromisoformat(fixture['timestamp'])
                        label = stamp.astimezone(ZoneInfo('Europe/Madrid')).strftime('%H:%M')
                        if fixture.get('estimated'):
                            label += ' (estimado)'
                        if fixture.get('started'):
                            label += ' (sin resultado)'
                        hours.append(label)
                    hours_label = ' · '.join(hours) if hours else 'Sin horarios publicados: comprobar manualmente'
                    if hours and len(fixtures) < remaining:
                        hours_label += f' · Faltan {remaining - len(fixtures)} horarios por publicar'
                    if rival.get('pair_cancelled'):
                        hours_label += f' · {rival["pair_cancelled"]} cancelado(s); {effective_total} partidos efectivos'
                    probabilities = []
                    for horizon in (4, 5, 6):
                        observed = next((row for row in stats.get('draw_horizons', [])
                            if row['initial_without_draw'] == len(sequence) and row['horizon'] == horizon), {})
                        if horizon > effective_total or len(sequence) >= horizon:
                            probabilities.append('Plazo no disponible')
                        elif not observed.get('sample') or observed.get('draw_pct') is None:
                            probabilities.append('Sin muestra (n=0)')
                        else:
                            probabilities.append(f'{observed["draw_pct"]:.2f}% (n={observed["sample"]})')
                    identity = (league, *sorted((name_key(a), name_key(b))))
                    selected.setdefault(identity, (fixtures[0]['timestamp'] if fixtures else '9999',
                        [league, a, b, sequence or 'Sin partidos', f'[{len(sequence) + 1}]', hours_label,
                         total, draws, fmt_pct(draws * 100 / total), *probabilities]))
    items = sorted(selected.values(), key=lambda row: (row[0], row[1][:3]))
    return ('<section class="dashboard-section" id="draw-series-pairs">'
            '<h2>A por su primer empate · Series con empate &gt;80%</h2>'
            '<p class="section-subtitle">Parejas de los grupos configurados y parejas importadas evaluadas, '
            'sin duplicar A-B y B-A. Mas del 80% de las series historicas completas de exactamente 6 '
            'partidos tuvieron al menos un empate. SEC muestra los resultados de A en las ultimas 8 horas; '
            'la pareja desaparece al registrar su primer empate o agotar los partidos efectivos. '
            'Se asume que SEC corresponde al inicio de la serie actual. [n] indica el siguiente partido. '
            'Horarios pendientes de Madrid, ordenados por el proximo partido; sin horario al final.</p>'
            '<p class="section-subtitle">E≤4/5/6: al menos un empate desde el siguiente partido hasta ese '
            'plazo, solo entre series historicas que tampoco empataron en los primeros partidos indicados '
            'por SEC. Cada porcentaje tiene su propia muestra; las series incompletas solo cuentan si '
            'ya se conoce un empate en el tramo. Los totales sin orden conocido solo aportan al horizonte '
            '6 sin condicion previa. Los cancelados reducen los plazos disponibles. '
            'Sin minimo de muestra; el porcentaje historico no garantiza un empate.</p>'
            + (render_table(['Liga', 'Jugador A', 'Jugador B', 'SEC', 'Siguiente partido',
                             'Horarios pendientes (Madrid)', 'Series de 6 (n)', 'Series con empate',
                             '% con empate en 6', 'E≤4', 'E≤5', 'E≤6'],
                            [item[1] for item in items], numeric_columns={4, 6, 7, 8, 9, 10, 11}, seq_columns={3})
               if items else '<p>No hay parejas pendientes de primer empate que cumplan las condiciones.</p>')
            + '</section>')


def render_eadriatic_possible_pairs(data):
    excluded = {tuple(item) for item in data.get('h2h_exclusions', [])}
    rows = []
    for pair in data.get('eadriatic_possible_pairs', []):
        a, b = pair['player'], pair['rival']
        if (not new_table_pair_allowed(data, 'EADRIATIC', a, b)
                or ('EADRIATIC', name_key(a), name_key(b)) in excluded
                or ('EADRIATIC', name_key(b), name_key(a)) in excluded):
            continue
        stamp = datetime.fromisoformat(pair['last_result']).astimezone(ZoneInfo('Europe/Madrid'))
        rows.append([a, b, pair['observed'], pair['possible_remaining'],
                     stamp.strftime('%d/%m %H:%M'),
                     ' / '.join(datetime.fromisoformat(f['timestamp']).astimezone(ZoneInfo('Europe/Madrid')).strftime('%d/%m %H:%M')
                                for f in pair.get('estimated_fixtures', [])) or 'Sin estimacion fiable',
                     pair.get('estimate_status', 'Por confirmar manualmente')])
    return ('<section class="dashboard-section" id="eadriatic-possible-pairs">'
            '<h2>Eadriatic: posibles partidos pendientes</h2>'
            '<p class="section-subtitle">Parejas observadas en resultados importados de las '
            'últimas 8 horas, sin horarios publicados. Se estima lo que falta hasta 6 '
            'encuentros, suponiendo que la serie continúe y que no falten resultados. '
            'No es un calendario confirmado: puede haber partidos ya jugados, cancelaciones '
            'o cambios de grupo. Horarios estimados: +75 min entre partidos, excepto del 2 al 3 (+90 min). Se necesita un inicio manual o una pauta no ambigua; el paso del tiempo no cuenta como resultado. Se evalúan estas parejas como '
            'candidatos solo si ambos jugadores están activos en tracked_players.txt y cumplen los filtros estadísticos.</p>'
            + (render_table(['Jugador', 'Rival', 'Registrados (8 h)', 'Posibles pendientes hasta 6',
                             'Último resultado (Madrid)', 'Horarios estimados pendientes (Madrid)', 'Estado'], rows, numeric_columns={2, 3})
               if rows else '<p>Calendario oficial disponible: se utilizan sus horarios.</p>' if data.get('eadriatic_calendar_available')
               else '<p>No hay parejas recientes importadas con posibles partidos pendientes sin calendario.</p>')
            + '</section>')


def render_daily_pair_watch(data, current_streaks=None):
    indicators = {(league, row['player_key']): row.get('indicator')
                  for league, rows in (current_streaks or {}).get('leagues', {}).items()
                  for row in rows if row.get('player_key')}
    markers = {'GREEN': '\U0001f7e2', 'RED': '\U0001f534'}
    reference = datetime.fromisoformat(data['daily_pair_watch_reference']) if data.get('daily_pair_watch_reference') else datetime.now(timezone.utc)
    excluded = {tuple(item) for item in data.get('h2h_exclusions', [])}
    selected = {}
    for league, payload in data.get('leagues', {}).items():
        for group in candidate_groups(data, league, payload):
            for player in group.get('recent_h2h', {}).get('players', []):
                for rival in player.get('rivals', []):
                    a, b = player['player'], rival['rival']
                    identity = (league, name_key(a), name_key(b))
                    recent = rival.get('last20', {})
                    total_pct, recent_pct = rival.get('historical_win_pct'), recent.get('win_pct')
                    if (identity in excluded or not new_table_pair_allowed(data, league, a, b)
                            or not rival.get('historical_played') or total_pct is None or total_pct <= 35
                            or recent.get('available') != 20 or recent_pct is None or recent_pct <= 35):
                        continue
                    sequence, fixture, metadata = daily_watch_state(rival, reference)
                    if fixture is None:
                        continue
                    green = not sequence.endswith('V')
                    stamp = datetime.fromisoformat(fixture['timestamp'])
                    estimated = fixture['estimated']
                    hour = stamp.astimezone(ZoneInfo('Europe/Madrid')).strftime('%H:%M') if stamp else '\u2014'
                    if estimated:
                        hour += ' (estimado)'
                    marker = markers.get(indicators.get((league, name_key(a))), '')
                    player_label = f'{marker} {a}' if marker else a
                    rival_marker = markers.get(indicators.get((league, name_key(b))), '')
                    rival_label = f'{rival_marker} {b}' if rival_marker else b
                    selected[identity] = ([league, player_label, rival_label, fmt_pct(total_pct), fmt_pct(recent_pct),
                                           sequence or 'Sin resultados (8 h)', hour], 'daily-pair-pending' if '?' in sequence else 'daily-pair-green' if green else '', stamp, metadata)
    items = sorted(selected.values(), key=lambda item: (item[2] is None, item[2] or datetime.max.replace(tzinfo=timezone.utc), item[0][:3]))
    return ('<section class="dashboard-section" id="daily-pair-watch">'
            '<h2>Parejas con V% total y V%20 superiores al 35%</h2>'
            '<p class="section-subtitle">Grupos configurados y parejas importadas evaluadas. Ambos '
            'porcentajes deben ser estrictamente mayores del 35%; V%20 requiere 20 enfrentamientos. '
            'Secuencia de A frente a B en las ultimas 8 horas, incluso si cruza medianoche. '
            'Verde: ultimo resultado E o D, o sin resultados registrados en las ultimas 8 horas. '
            'Los puntos junto a A y B copian sus indicadores de Current Streaks (ultimas 8 horas); no son el color de la fila. Sin resultados registrados no confirma que no se haya jugado. Proximo partido: hora de Madrid, orden cronologico ascendente y solo partidos posteriores a ahora menos 15 minutos; los estimados se indican. ? significa resultado pendiente de un partido anterior a ese limite; la fila se marca en amarillo.</p>'
            '<p class="section-subtitle">Ventana movil de 8 horas.</p>'
            '<style>#daily-pair-watch tr.daily-pair-green td {background:#dcfce7;color:#14532d;} #daily-pair-watch tr.daily-pair-pending td {background:#fef3c7;color:#92400e;} #daily-pair-watch tr[hidden] {display:none;}</style>'
            + (render_table(['Liga', 'Jugador A', 'Rival B', 'V% total', 'V%20', 'Secuencia (8 h)', 'Proximo partido'],
                            [row for row, _, _, _ in items], numeric_columns={3, 4}, seq_columns={5},
                            row_classes=[color for _, color, _, _ in items])
               if items else '<p>No hay parejas que cumplan ambos porcentajes con 20 enfrentamientos y un partido posterior a ahora menos 15 minutos.</p>')
            + '</section>'
            + '<script type="application/json" id="daily-pair-watch-data">'
            + json.dumps([metadata for _, _, _, metadata in items], ensure_ascii=True).replace('<', r'\u003c')
            + '</script><script>' + (BASE / 'web_tracker' / 'daily_pair_watch.js').read_text(encoding='utf-8') + '</script>')


def candidate_form_warning(data, league, player, rival):
    lookup = {(row['league'], row['player_key']): row for row in data.get('candidate_form', [])}
    a, b = lookup.get((league, name_key(player))), lookup.get((league, name_key(rival)))
    if not a or not b or not a.get('played') or not b.get('played'):
        return ''
    colors = {'RED': 'rojo', 'NONE': 'blanco', 'GREEN': 'verde'}
    combination = (a.get('indicator'), b.get('indicator'))
    if combination not in {('RED', 'GREEN'), ('RED', 'NONE'), ('NONE', 'GREEN')}:
        return ''
    severe = combination == ('RED', 'GREEN')
    severity = 'severe' if severe else 'caution'
    headline = (f'ALERTA: evitar apostar por {player}. Gravedad alta. ' if severe else
                f'AVISO: {player} tiene peor forma que {rival}. Precaucion. ')
    def details(name, row):
        return (f'{name} {colors[row["indicator"]]}: '
                f'{row["wins"]}/{row["played"]} victorias ({row["win_pct"]:.2f}%), '
                f'{row["losses"]}/{row["played"]} derrotas ({row["loss_pct"]:.2f}%). ')
    return (f'<strong class="candidate-form-warning candidate-form-{severity}">'
            + text(headline + details(player, a) + details(rival, b)
                   + 'Forma de las ultimas 8 h.') + '</strong> ')


def render_bet_candidates(data):
    excluded = {tuple(item) for item in data.get('h2h_exclusions', [])}
    candidates = {}
    for league, payload in data.get('leagues', {}).items():
        for group in candidate_groups(data, league, payload):
            for player in group.get('recent_h2h', {}).get('players', []):
                for rival in player.get('rivals', []):
                    a, b = player['player'], rival['rival']
                    identity = (league, name_key(a), name_key(b))
                    if identity in excluded or not new_table_pair_allowed(data, league, a, b):
                        continue
                    short_allowed = recent_h2h_row_class(rival, data.get('h2h_min_gap', -10), inclusive=True)
                    result = candidate(rival, 6, league=league, include_short_horizons=bool(short_allowed))
                    if result:
                        order, line = result
                        first_match = line.startswith('[1] ')
                        line = text(f'{league} {a} - {b} {line}')
                        level, warnings = six_rating(rival) or (None, [])
                        warning = (' <span class="candidate-warning">⚠ '
                                   + text(' · '.join(warnings)) + '</span>') if warnings else ''
                        if level is not None:
                            label = 'Excepción por mejora en últimos 20' if level == 4 else f'Nivel {level}'
                            line = f'<span class="candidate-level-{level}">{label} · {warning} {line}</span>'
                        warning = candidate_form_warning(data, league, a, b)
                        line = f'<span class="candidate-entry" data-first-match="{str(first_match).lower()}">{warning}{line}</span>'
                        candidates[identity] = (order, line)
    lines = [line for _, line in sorted(candidates.values())]
    section = ('<div class="candidate-horizon" data-horizon="6">'
               '<h3>Candidatos a 6 partidos · 3, 6, 12, 24, 48, 96</h3>'
               '<label><input type="checkbox" class="hide-first-match"> Ocultar candidatos con [1]</label>'
               + ('<pre class="candidate-list">' + ''.join(lines) + '</pre>'
                  if lines else '<p>No hay candidatos que cumplan los requisitos.</p>')
               + '<p class="candidate-filter-empty" hidden>No hay candidatos visibles con este filtro.</p></div>')
    return ('<section class="dashboard-section" id="bet-candidates">'
            '<h2>Posibles candidatos</h2>'
            '<p class="section-subtitle">Plazo único de hasta 6 partidos para la primera victoria. '
            'Se incluyen los candidatos que cumplen los criterios de 6 y los que cumplen los de 4 o 5 '
            'en algún paso de la serie sin victoria. Para estos últimos se exige V% y V%20 ≥35%, '
            'media ≥40%, probabilidad ≥90% y muestra n ≥10 en el primer plazo que cumple. '
            'Se excluye cualquier pareja con más del 5% de series completas de 6 sin victoria. '
            'El criterio habitual de 6 y el traslado con n &lt;10 requieren al menos 8 series completas de 6. '
            'El criterio habitual de 6 exige tambi?n V% &gt;30% y Dif. ≥−10 pp, con excepción por Dif.20 &gt;0 '
            'en 20 enfrentamientos recientes completos. '
            'Nivel 1 (verde): Dif. &gt;0; nivel 2 (amarillo): −5 ≤ Dif. ≤0; '
            'nivel 3 (naranja): −10 ≤ Dif. &lt;−5. Advertencias: 8–9 series o 5% sin V. Cada línea de 6 termina con n y el porcentaje de series sin victoria. '
            'Primera V por partido cuenta una vez cada serie completa con orden conocido. '
            'Los seis partidos y «Ninguna V» usan esa misma muestra. El n de «Sin V» también puede incluir '
            'series de las que solo se conocen los totales. '
            'Proximo partido: porcentaje historico de ganar solo el siguiente encuentro. '
            'Hasta partido 6: porcentaje de lograr al menos una victoria desde ahora hasta el sexto incluido, '
            'no de ganar exclusivamente el sexto. Ambos usan solo series sin victorias en los partidos '
            'previos de SEC y muestran su propia muestra n. '
            'Sin muestra no equivale a 0%; un 100% historico no garantiza una victoria. '
            'Los resultados incompletos solo cuentan si ya resuelven el acierto; los totales sin orden conocido '
            'no permiten condicionar a un prefijo sin victorias. Las cancelaciones se indican sin porcentaje comparable. '
            'Sin victorias de A en SEC. Avisos de forma (ultimas 8 h): rojo-verde, alerta grave; rojo-blanco y blanco-verde, precaucion. Blanco indica estado neutro, no ausencia de datos. '
            '[n] indica el siguiente partido y el importe corresponde a ese paso de la progresión. '
            'Horarios de Madrid. En Eadriatic, solo si no hay calendario oficial reciente disponible, se incluyen candidatos sin calendario para revisar manualmente horarios y resultados; los pasos e importes se basan en los resultados registrados y pueden estar desactualizados. En GT se omiten parejas sin horario. Un partido iniciado sin resultado '
            'se conserva con advertencia y número provisional hasta confirmar su resultado; '
            'los horarios que faltan se indican. Cada pareja aparece una sola vez.</p>'
            + '<style>#bet-candidates .candidate-form-warning {white-space:normal;} #bet-candidates .candidate-form-severe {color:#991b1b;background:#fee2e2;} #bet-candidates .candidate-form-caution {color:#9a3412;background:#ffedd5;} #bet-candidates .candidate-list > .candidate-entry {display:block;} '
            '#bet-candidates .candidate-list > .candidate-entry[hidden], '
            '#bet-candidates .candidate-filter-empty[hidden] {display:none;}</style>'
            + section + '</section><script>'
            + (BASE / 'web_tracker' / 'candidate_start_filter.js').read_text(encoding='utf-8')
            + '</script>')


def render_draw_candidates(data):
    excluded = {tuple(item) for item in data.get('h2h_exclusions', [])}
    selected = {}
    for league, payload in data.get('leagues', {}).items():
        for group in candidate_groups(data, league, payload):
            for player in group.get('recent_h2h', {}).get('players', []):
                for rival in player.get('rivals', []):
                    a, b = player['player'], rival['rival']
                    if (not new_table_pair_allowed(data, league, a, b)
                            or (league, name_key(a), name_key(b)) in excluded
                            or (league, name_key(b), name_key(a)) in excluded):
                        continue
                    result = draw_candidate(rival, league)
                    if result is None:
                        continue
                    horizon, order, line, sample = result
                    identity = (league, *sorted((name_key(a), name_key(b))))
                    selected.setdefault(identity, (horizon, order, line, sample, league, a, b))
    sections = []
    for horizon in (6,):
        lines = []
        for _, _, line, sample, league, a, b in sorted(
                (r for r in selected.values() if r[0] == horizon), key=lambda r: (r[1], r[4:])):
            css = ' draw-small-sample' if sample < 10 else ''
            lines.append(f'<span class="candidate-entry{css}" data-first-match="{str(line.startswith("[1] ")).lower()}">'
                         + text(f'{league} {a} - {b} {line}') + '</span>')
        sections.append(f'<div class="candidate-horizon" data-horizon="{horizon}">'
                        f'<h3>Candidatos al primer empate hasta el partido {horizon}</h3>'
                        '<label><input type="checkbox" class="hide-first-match"> Ocultar candidatos con [1]</label>'
                        + ('<pre class="candidate-list">' + ''.join(lines) + '</pre>' if lines
                           else '<p>No hay candidatos que cumplan los requisitos.</p>')
                        + '<p class="candidate-filter-empty" hidden>No hay candidatos visibles con este filtro.</p></div>')
    return ('<section class="dashboard-section" id="draw-candidates"><h2>Candidatos al primer empate</h2>'
            '<p class="section-subtitle">Mas del 80% de las series completas de 6 tuvieron empate y '
            'mas del 80% de los casos comparables sin empate hasta ahora consiguieron uno antes de '
            'terminar el sexto partido (incluido). Todos los candidatos se agrupan en un unico plazo '
            'de 6 partidos, sin duplicar parejas. Sin empate en SEC y con partidos efectivos pendientes. '
            'Cada porcentaje muestra su propia muestra n; las muestras menores de 10 aparecen en naranja. '
            '[n] es el siguiente partido. Horas de Madrid; los resultados pendientes no avanzan el paso. '
            'Sin calendario solo se admite Eadriatic cuando no esta disponible el calendario oficial reciente. '
            'Los importes no se calculan para este bloque. Los puntos de Current Streaks describen victorias '
            'y derrotas, no la probabilidad de empate.</p>'
            '<style>#draw-candidates .candidate-entry {display:block;} '
            '#draw-candidates .draw-small-sample {background:#ffedd5;color:#9a3412;} '
            '#draw-candidates .candidate-entry[hidden], #draw-candidates .candidate-filter-empty[hidden] {display:none;}</style>'
            + ''.join(sections) + '</section><script>'
            + (BASE / 'web_tracker' / 'candidate_start_filter.js').read_text(encoding='utf-8').replace(
                '#bet-candidates', '#draw-candidates') + '</script>')


def render_underdog_matchups(data):
    excluded = {tuple(item) for item in data.get('h2h_exclusions', [])}
    selected = {}
    for league, payload in data.get('leagues', {}).items():
        for group in payload.get('groups', []):
            for player in group.get('recent_h2h', {}).get('players', []):
                for rival in player.get('rivals', []):
                    a, b = player['player'], rival['rival']
                    identity = (league, name_key(a), name_key(b))
                    if identity in excluded or not new_table_pair_allowed(data, league, a, b):
                        continue
                    total = rival.get('historical_played', 0)
                    wins = rival.get('historical_wins', 0)
                    losses = rival.get('historical_losses', 0)
                    sequence = rival.get('current_pair_sequence', rival.get('sequence', ''))
                    if not total or wins * 100 <= 30 * total or 'V' in sequence:
                        continue
                    effective_total = max(0, 6 - rival.get('pair_cancelled', 0))
                    remaining = max(0, effective_total - len(sequence))
                    fixtures = rival.get('pair_fixtures', [])[:remaining]
                    hours = []
                    for fixture in fixtures:
                        stamp = datetime.fromisoformat(fixture['timestamp'])
                        label = stamp.astimezone(ZoneInfo('Europe/Madrid')).strftime('%d/%m %H:%M')
                        if fixture['started']:
                            label += ' (sin resultado)'
                        hours.append(label)
                    if remaining == 0:
                        hours_label = f'{effective_total} partidos efectivos disputados'
                    elif not hours:
                        hours_label = 'Sin horarios publicados'
                    else:
                        hours_label = ' · '.join(hours)
                        if len(hours) < remaining:
                            hours_label += f' · Faltan {remaining - len(hours)} horarios por publicar'
                    if rival.get('pair_cancelled'):
                        hours_label += f' · {rival["pair_cancelled"]} cancelado(s); {effective_total} partidos efectivos'
                    stats = rival.get('pair_stats', {})
                    sample, failures = stats.get('complete_series', 0), stats.get('zero_win_series', 0)
                    since = stats.get('series_since_failure')
                    since_label = (since if since is not None else f'Nunca en {sample} series'
                                   if sample and failures == 0 else '—')
                    interval = stats.get('failure_interval_mean')
                    interval_label = f'{interval:.2f}' if interval is not None else '—'
                    row = [league, a, b, fmt_pct(wins * 100 / total), fmt_pct(losses * 100 / total),
                           sequence or 'Sin partidos', hours_label,
                           failures if sample else '—', sample,
                           fmt_pct(failures * 100 / sample) if sample else '—', since_label, interval_label]
                    order = fixtures[0]['timestamp'] if fixtures else '9999'
                    selected[identity] = (order, row)
    rows = [row for _, row in sorted(selected.values(), key=lambda item: (item[0], item[1][:3]))]
    return (
        '<details class="dashboard-section match-panel dashboard-fold" id="underdog-matchups">'
        '<summary><h2>A por su primera victoria · A &gt;30%</h2></summary>'
        '<p class="section-subtitle">Parejas de los grupos actuales: porcentaje histórico de A superior al 30% '
        'en sus enfrentamientos. SEC muestra los resultados de A '
        'en las últimas 8 horas. La pareja desaparece en la siguiente actualización cuando A gana. '
        'Se muestran todos los horarios publicados pendientes hasta completar seis partidos, en Madrid; '
        'los partidos iniciados sin resultado confirmado siguen pendientes. No se inventan horarios ausentes.</p>'
        '<p class="section-subtitle">Los cancelados no cuentan en SEC ni en la numeración y se descuentan '
        'del total disponible de seis. Los porcentajes históricos V≤4/5/6 mantienen sus horizontes originales.</p>'
        '<p class="section-subtitle">Sin V en 6: número de series históricas completas de esta pareja '
        'en las que A no ganó ninguno de los seis encuentros, sobre el total de series completas. '
        'Cada dirección se analiza por separado, sin agrupar otras parejas ni condicionar el histórico '
        'a la SEC o los porcentajes actuales. Sesiones inferidas por pausas de más de 90 minutos del jugador; '
        'Se añaden secuencias diarias históricas de exactamente seis partidos de la pareja, '
        'sin duplicar los encuentros ya registrados. Los días actuales no se usan como archivo cerrado. '
        'Las series incompletas no cuentan como fallos; el histórico detallado puede tener cobertura parcial. '
        '— significa que no hay series completas registradas.</p>'
        '<p class="section-subtitle">Desde último sin V: series completas posteriores al último caso; '
        '0 si fue la última serie registrada. Media entre sin V: distancia media, en series completas, '
        'entre casos consecutivos (dos casos seguidos dan 1); requiere al menos dos casos. '
        'Solo se cuentan series observadas de esta pareja, no días ni partidos. Las series incompletas '
        'y los huecos del histórico no se incluyen.</p>'
        + render_table(['Liga', 'Jugador A', 'Rival B', 'V% A', 'V% B', 'SEC', 'Horarios pendientes (Madrid)',
                        'Sin V en 6', 'Series de 6', '% sin V', 'Desde último sin V', 'Media entre sin V'], rows,
                       numeric_columns={3, 4, 7, 8, 9, 10, 11}, seq_columns={5},
                       header_titles={10: 'Series completas registradas desde el último caso de seis partidos sin victoria',
                                      11: 'Media de series completas entre casos consecutivos; mínimo dos casos'})
        + ('<p class="section-subtitle">No hay parejas que cumplan estas condiciones.</p>' if not rows else '')
        + '</details>'
    )


def render_recent_group_h2h_dashboard(data):
    excluded = set(tuple(item) for item in data.get("h2h_exclusions", []))
    def probability_lookup(rival):
        return {(r['league'], r['initial_without_win'], r['horizon']): r
                for r in rival.get('pair_stats', {}).get('pair_horizons', [])}
    selected = []
    for league, payload in data.get("leagues", {}).items():
        for group in payload.get("groups", []):
            for player in group.get("recent_h2h", {}).get("players", []):
                for rival in player["rivals"]:
                    if not new_table_pair_allowed(data, league, player["player"], rival["rival"]):
                        continue
                    color = recent_h2h_row_class(rival, data.get("h2h_min_gap", -10))
                    if color and (league, name_key(player["player"]), name_key(rival["rival"])) not in excluded:
                        selected.append((league, group.get("label") or group.get("group_id", ""), player["player"], rival, color))
    selected.sort(key=lambda item: (
        datetime.fromisoformat(item[3]["next_match"]) if item[3].get("next_match")
        else datetime.max.replace(tzinfo=timezone.utc), item[0], item[2], item[3]["rival"]
    ))
    rows = [
        [league, player, rival["rival"],
         fmt_pct(rival["historical_win_pct"]), matchup_gap(rival),
         *last20_cells(rival.get('last20', {})), rival["sequence"] or "Sin partidos", next_group_match_label(rival)]
        + matchup_win_estimates(league, rival, probability_lookup(rival),
                                data.get("six_match_stats", {}).get("minimum_prior", 20))
        for league, label, player, rival, color in selected
    ]
    probability_notes = {}
    for index, (_, _, _, rival, _) in enumerate(selected):
        for row in rival.get('pair_stats', {}).get('pair_horizons', []):
            if row['initial_without_win'] == 0:
                column = {4: 9, 5: 10, 6: 11}[row['horizon']]
                probability_notes[(index, column)] = (
                    f"Sin condicionar a SEC: {fmt_pct(row['win_pct'])} (n={row['sample']}). "
                    "La cifra principal usa solo series sin victorias hasta el partido actual de SEC.")
    return (
        '<details class="dashboard-section match-panel dashboard-fold" id="recent-group-h2h">'
        '<summary><h2>Enfrentamientos destacados — últimas 8 horas</h2></summary>'
        '<p class="section-subtitle">Filas verdes: sin victorias en las últimas 8 horas '
        'y más de un 35% de victorias histórico, con más de 20 enfrentamientos históricos entre ambos. '
        f'Diferencia histórica A−B ≥ {data.get("h2h_min_gap", -10):g} puntos. '
        'Horario de Madrid. Ordenadas por hora de comienzo; sin horario al final. '
        'Los partidos iniciados sin resultado confirmado siguen visibles; el calendario no confirma si continúan en juego.</p>'
        '<p class="section-subtitle">Estimaciones: ≥1 victoria desde ahora hasta completar 4, 5 o 6 partidos, '
        'usando solo series de esta pareja (A frente a B), sin filtrar por porcentaje previo ni diferencia de victorias. '
        'Se asume que los partidos de las últimas 8 horas corresponden al inicio de una misma serie. '
        'n = series de esta pareja sin victorias en los primeros partidos indicados por SEC y con resultado conocido para ese horizonte; sin muestra se muestra —.</p>'
        '<p class="section-subtitle">Despliega un porcentaje para ver también la frecuencia desde el primer partido. '
        'Se aprovechan los primeros seis encuentros de sesiones más largas, las series cortas con victoria ya confirmada '
        'y las secuencias diarias por rival guardadas en los TXT, sin duplicar fechas cubiertas ni inventar horas; '
        'no se crean series solapadas para aumentar n. Son frecuencias observadas en el histórico disponible.</p>'
        '<p class="section-subtitle">Si un TXT solo conserva los totales de seis partidos, puede aportar a V≤6 '
        'desde el inicio, pero no a V≤4, V≤5 ni a una SEC ya comenzada: falta el orden de las victorias. '
        'Por eso las muestras de las columnas pueden ser distintas.</p>'
        '<p class="section-subtitle">V%20 y Dif.20: últimos 20 enfrentamientos finalizados entre ambos; '
        '— si faltan partidos con resultado registrado. Dif. se expresa en puntos porcentuales.</p>'
        + render_gap_filters()
        + (render_table(["Liga", "Jugador", "Rival", "V%",
                         "Dif.", "V%20", "Dif.20", "Sec", "Próx.", "V≤4", "V≤5", "V≤6"], rows,
                        numeric_columns={3, 4, 5, 6, 9, 10, 11}, row_classes=[item[4] for item in selected],
                        cell_notes=probability_notes,
                        header_titles={5: 'V% de los últimos 20 enfrentamientos', 6: 'Diferencia A−B en los últimos 20 enfrentamientos (pp)',
                                       8: 'Próximo partido (Madrid)', 9: '≥1 victoria hasta completar 4 partidos',
                                       10: '≥1 victoria hasta completar 5 partidos', 11: '≥1 victoria hasta completar 6 partidos'})
           if rows else '<p class="section-subtitle">No hay enfrentamientos destacados.</p>')
        + '</details>' + render_gap_filter_script('recent-group-h2h')
    )


def render_gap_filters():
    return ('<div class="upcoming-filters" data-gap-filters><span>Dif.:</span>'
            + ''.join(f'<label><input type="checkbox" value="{threshold}"> ≥{threshold}</label>'
                      for threshold in (0, 5, 10))
            + '</div><p class="section-subtitle" data-gap-empty hidden>'
            'No hay enfrentamientos que coincidan con este filtro.</p>')


def render_gap_filter_script(section_id):
    script = (BASE / 'web_tracker' / 'h2h_gap_filters.js').read_text(encoding='utf-8')
    return '<script>' + script + f'\ninitH2HGapFilters({json.dumps(section_id)});</script>'


def matchup_win_estimates(league, rival, lookup, minimum_prior):
    played = rival["played"]
    if rival["wins"]:
        return ["—"] * 3
    values = []
    for horizon in (4, 5, 6):
        row = lookup.get((league, played, horizon))
        values.append(f'{fmt_pct(row["win_pct"])} (n={row["sample"]})'
                      if played < horizon and row and row["sample"] else "—")
    return values




def new_table_pair_allowed(data, league, player, rival):
    excluded = {tuple(key) for key in data.get('excluded_player_keys', [])}
    return (league, name_key(player)) not in excluded and (league, name_key(rival)) not in excluded


def matchup_gap(rival):
    total = rival.get('historical_played', 0)
    if not total or 'historical_losses' not in rival:
        return '—'
    return f'{(rival["historical_wins"] - rival["historical_losses"]) * 100 / total:+.2f}'


def new_statistics_records(records, excluded_keys):
    return [record for record in records if is_operational_record(record, excluded_keys)]


def pair_repeat_cell(sample, field):
    if not sample or sample.get(field) is None:
        return "\u2014"
    count = sample.get(field.replace('_pct', '_sample'), sample.get('sample', 0))
    return f"{fmt_pct(sample[field])} (n={count})" if count else "\u2014"


def render_active_repeat_matches(data):
    stats = data.get('six_match_stats', {})
    excluded = {tuple(r) for r in data.get('h2h_exclusions', [])}
    bettable = {tuple(r) for r in data.get('bettable_keys', [])}
    selected = []
    for league, payload in data.get('leagues', {}).items():
        for group in payload.get('groups', []):
            for player in group.get('recent_h2h', {}).get('players', []):
                for rival in player['rivals']:
                    if not new_table_pair_allowed(data, league, player['player'], rival['rival']):
                        continue
                    a, b = name_key(player['player']), name_key(rival['rival'])
                    if (league, a, b) in excluded or ('bettable_keys' in data and ((league, a) not in bettable or (league, b) not in bettable)):
                        continue
                    sequence = rival.get('sequence', '')
                    if not 2 <= len(sequence) < 6 or sequence.count('V') != 1 or sequence.index('V') not in (0, 1):
                        continue
                    played = len(sequence)
                    prior = rival.get('historical_played', 0) - played
                    wins = rival.get('historical_wins', 0) - 1
                    if prior < stats.get('minimum_prior', 20) or wins < 0:
                        continue
                    pct = wins / prior * 100
                    losses = rival.get('historical_losses')
                    prior_gap = (f'{(wins - (losses - sequence.count("D"))) * 100 / prior:+.2f}'
                                 if losses is not None else '—')
                    if pct < 30:
                        continue
                    band = REPEAT_BANDS[0 if pct > 40 else 1 if pct >= 35 else 2]
                    position = sequence.index('V') + 1
                    individual = rival.get('pair_stats', {})
                    pair_lookup = {(r['league'], r['win_position'], r['played']): r
                                   for r in individual.get('pair_repeat_rows', [])}
                    pair_sample = pair_lookup.get((league, position, played))
                    lookup = {(r['league'], r['band'], r['win_position'], r['played']): r
                              for r in individual.get('active_repeat_rows', [])}
                    gap_lookup = {(r['league'], r['band'], r['gap_threshold'], r['win_position'], r['played']): r
                                  for r in individual.get('active_repeat_gap_rows', [])}
                    sample = lookup.get((league, band, position, played))
                    gap = ((wins - (losses - sequence.count('D'))) * 100 / prior
                           if losses is not None else None)
                    threshold = next((value for value in (10, 5, 0) if gap is not None and gap > value), None)
                    gap_sample = gap_lookup.get((league, band, threshold, position, played))
                    gap_values = [pair_repeat_cell(gap_sample, field)
                                  for field in ('next_win_pct', 'repeat_by_4_pct', 'repeat_by_5_pct', 'repeat_by_6_pct')]
                    values = [pair_repeat_cell(sample, field)
                              for field in ('next_win_pct', 'repeat_by_4_pct', 'repeat_by_5_pct', 'repeat_by_6_pct')]
                    filtered_values = [
                        {'>40%': '>40', '35–40% (incluidos)': '35–40', '30–<35%': '30–<35'}[band],
                        sample['sample'] if sample else 0, *values]
                    values = [pair_repeat_cell(pair_sample, field)
                              for field in ('next_win_pct', 'repeat_by_4_pct', 'repeat_by_5_pct', 'repeat_by_6_pct')]
                    selected.append((rival.get('next_match'), [league, player['player'], rival['rival'], fmt_pct(pct),
                        prior_gap, *last20_cells(rival.get('prior20', {})),
                        'Pareja',
                        sequence, position, next_group_match_label(rival), pair_sample['sample'] if pair_sample else 0, *values],
                        [f'{">" + str(threshold) if threshold is not None else "—"}',
                         gap_sample['sample'] if gap_sample else 0, *gap_values], filtered_values))
    selected.sort(key=lambda r: (datetime.fromisoformat(r[0]) if r[0] else datetime.max.replace(tzinfo=timezone.utc), r[1][:3]))
    variants = {(index, column): value for index, row in enumerate(selected)
                for column, value in zip((7, 11, 12, 13, 14, 15), row[2])}
    filtered_variants = {(index, column): value for index, row in enumerate(selected)
                         for column, value in zip((7, 11, 12, 13, 14, 15), row[3])}
    return ('<section class="dashboard-section" id="active-repeat-matches">'
            '<h2>Repetir victoria · parejas de los grupos actuales</h2>'
            '<p class="section-subtitle">Una única victoria, en el primer o segundo encuentro, y entre dos y cinco '
            'partidos disputados. Se asume que la secuencia de las últimas 8 horas es el inicio de la serie. '
            'V% previo descuenta del histórico los partidos de esa secuencia. Las muestras comparables tienen '
            'la misma pareja (A frente a B), posición de la victoria y número de partidos disputados, '
            'sin ninguna segunda victoria hasta ese momento. Los porcentajes corresponden a partidos posteriores '
            'al último disputado. — indica horizonte agotado o sin muestra. Horario de Madrid.</p>'
            '<p class="section-subtitle">Muestra ampliada: todas las series ordenadas de esta pareja, '
            'incluidas las secuencias de los TXT, sin exigir rango previo de V% ni 20 partidos anteriores. '
            'Las fechas ya cubiertas no se duplican. Los totales sin orden no permiten calcular una segunda victoria. '
            'V% y V% + Dif. conservan las muestras filtradas del histórico detallado.</p>'
            '<p class="section-subtitle">V%20 y Dif.20 usan los últimos 20 enfrentamientos anteriores a la secuencia (— si faltan registros). '
            'Muestra V% + Dif.: añade al rango de V% la mayor diferencia aplicable: >10, >5 o >0 pp. '
            'Son umbrales acumulativos, estrictos y medidos antes de la serie; para Dif.≤0 no hay muestra agrupada. '
            'Rng muestra el rango de V% o el umbral de Dif. según la muestra seleccionada. Cada porcentaje incluye su propio n de series de esta pareja con resultado conocido para ese plazo. La columna n corresponde al siguiente partido; sin muestra individual se muestra —.</p>'
            '<label class="upcoming-filters">Agrupar muestra: <select data-repeat-grouping>'
            '<option value="original">Pareja · muestra ampliada</option><option value="filtered">V%</option>'
            '<option value="alternative">V% + Dif.</option></select></label>'
            + render_gap_filters()
            + (render_table(['Liga', 'Jugador A', 'Rival B', 'V%', 'Dif.', 'V%20', 'Dif.20', 'Rng', 'Sec', 'V1',
                            'Próx.', 'n', 'V sig.', 'V≤4', 'V≤5', 'V≤6'], [r[1] for r in selected],
                           numeric_columns={3, 4, 5, 6, 9, 11, 12, 13, 14, 15}, cell_variants=variants,
                           cell_filtered_variants=filtered_variants,
                           header_titles={5: 'V% de los 20 enfrentamientos previos a la secuencia',
                               6: 'Diferencia A−B de los 20 enfrentamientos previos (pp)', 7: 'Rango de la muestra seleccionada',
                               9: 'Partido de la primera victoria', 10: 'Próximo partido (Madrid)', 11: 'Series comparables',
                               12: '% de victoria en el siguiente partido', 13: '% de otra victoria hasta completar 4 partidos',
                               14: '% de otra victoria hasta completar 5 partidos', 15: '% de otra victoria hasta completar 6 partidos'}) if selected else
               '<p class="section-subtitle">No hay parejas actuales con una única victoria inicial que cumplan los criterios.</p>')
            + '</section>' + render_gap_filter_script('active-repeat-matches')
            + '<script>' + (BASE / 'web_tracker' / 'h2h_repeat_samples.js').read_text(encoding='utf-8') + '</script>')




def render_first_win_followups(data):
    excluded = {tuple(item) for item in data.get('h2h_exclusions', [])}
    selected = {}
    for league, payload in data.get('leagues', {}).items():
        for group in candidate_groups(data, league, payload):
            for player in group.get('recent_h2h', {}).get('players', []):
                for rival in player.get('rivals', []):
                    a, b = player['player'], rival['rival']
                    identity = (league, name_key(a), name_key(b))
                    if identity in excluded or not new_table_pair_allowed(data, league, a, b):
                        continue
                    sequence = rival.get('current_pair_sequence', rival.get('sequence', ''))
                    if sequence.count('V') != 1:
                        continue
                    first = sequence.index('V')+1 if 'V' in sequence else '—'
                    lookup = {r['window']: r for r in rival.get('pair_stats', {}).get('first_win_followups', [])
                              if r['league'] == league and r['first_win_position'] == first}
                    values = []
                    for window in (1, 3, 4, 5, 0):
                        sample = lookup.get(window, {})
                        values.append(f'{fmt_pct(sample["win_pct"])} (n={sample["sample"]})'
                                      if sample.get('sample') and sample.get('win_pct') is not None else '—')
                    row = [league, a, b, fmt_pct(rival.get('historical_win_pct')), matchup_gap(rival),
                           *last20_cells(rival.get('last20', {})), sequence or 'Sin partidos', first,
                           next_group_match_label(rival), max((r['first_win_series'] for r in lookup.values()), default=0)
                           if first != '—' else '—',
                           *values]
                    selected[identity] = (rival.get('next_match') or '9999', row)
    rows = [row for _, row in sorted(selected.values(), key=lambda item: (item[0], item[1][:3]))]
    return ('<details class="dashboard-section match-panel dashboard-fold" id="first-win-followups">'
            '<summary><h2>Repetir victoria · ventanas según la primera victoria</h2></summary>'
            '<p class="section-subtitle">Parejas de los grupos actuales con exactamente una victoria de A en SEC: '
            'ya consiguieron la primera, pero todavía no la segunda. '
            'Frecuencia histórica de al menos otra victoria de A en los 3, 4 o 5 encuentros posteriores '
            'a la primera victoria de A de cada serie histórica. Esa primera victoria no se cuenta como repetición '
            'y se compara solo con series de esta pareja cuya primera victoria llegó en el mismo partido que V1 actual. '
            'No se filtra por rango de V% ni por el resto de SEC.</p>'
            '<p class="section-subtitle">La serie termina en el sexto partido: V1=1 permite +3/+4/+5; '
            'V1=2 permite +3/+4; V1=3 solo +3. Si V1=4 o 5, Otra V en restantes mide otra victoria '
            'hasta el sexto (quedan 2 o 1 partidos). Con V1=6 no queda ningún encuentro. '
            'Las parejas desaparecen cuando A obtiene su segunda victoria.</p>'
            '<p class="section-subtitle">V1–V2 consecutivas: porcentaje de series en las que la segunda victoria '
            'llegó justo en el encuentro siguiente a la primera, con su propio n. No cuenta una racha posterior '
            'si las dos primeras victorias estuvieron separadas. Se compara la misma posición de V1.</p>'
            '<p class="section-subtitle">Series con igual V1: series ordenadas cuya primera victoria llegó en esa posición. '
            'Cada porcentaje tiene su propio n: la ventana debe estar observada completa o contener ya otra victoria. '
            'Si falta el resto y no se ha observado otra victoria, no se cuenta como fallo. '
            'Se usan sesiones cerradas y secuencias de los TXT sin duplicarlas; los totales sin orden no se utilizan. '
            'Las ventanas no superan el sexto encuentro ni cruzan sesiones. V%20 y Dif.20 son los últimos 20 '
            'enfrentamientos disponibles. Los porcentajes se anclan a V1, no al siguiente partido pendiente.</p>'
            + (render_table(['Liga', 'Jugador A', 'Rival B', 'V%', 'Dif.', 'V%20', 'Dif.20', 'SEC', 'V1',
                             'Próx.', 'Series con igual V1', 'V1–V2 consecutivas', 'Otra V en +3', 'Otra V en +4', 'Otra V en +5',
                             'Otra V en restantes'], rows,
                            numeric_columns={3,4,5,6,8,10,11,12,13,14,15}, seq_columns={7},
                            header_titles={11: 'La segunda victoria llegó justo en el partido siguiente a la primera',
                                           12: 'Al menos otra victoria en los 3 partidos posteriores a la primera victoria',
                                           13: 'Al menos otra victoria en los 4 partidos posteriores a la primera victoria',
                                           14: 'Al menos otra victoria en los 5 partidos posteriores a la primera victoria',
                                           15: 'V1 en el cuarto o quinto: otra victoria en los 2 o 1 encuentros que quedan hasta el sexto'})
               if rows else '<p>No hay parejas actuales disponibles.</p>')
            + '</details>')


def render_first_win_window_candidates(data):
    excluded = {tuple(item) for item in data.get('h2h_exclusions', [])}
    selected = {}
    for league, payload in data.get('leagues', {}).items():
        for group in candidate_groups(data, league, payload):
            for player in group.get('recent_h2h', {}).get('players', []):
                for rival in player.get('rivals', []):
                    a, b = player['player'], rival['rival']
                    identity = (league, name_key(a), name_key(b))
                    if identity in excluded or not new_table_pair_allowed(data, league, a, b):
                        continue
                    result = first_win_window_candidate(rival, league, minimum_sample=5)
                    if result:
                        order, line = result
                        sequence = rival.get('current_pair_sequence', rival.get('sequence', ''))
                        mark = '*' if sequence.endswith('V') else ''
                        low_sample = first_win_window_candidate(rival, league) is None
                        selected[identity] = (order, low_sample, f'{mark}{league} {a} - {b} {line}')
    lines = [f'<span class="repeat-low-sample" hidden>{text(line)}</span>' if low_sample
             else f'<span>{text(line)}</span>'
             for _, low_sample, line in sorted(selected.values())]
    return ('<section class="dashboard-section" id="first-win-window-candidates">'
            '<h2>Candidatos a repetir victoria · primer plazo &gt;90% · máximo 5 apuestas</h2>'
            '<p class="section-subtitle">Parte de Ventanas según la primera victoria: exactamente una victoria '
            'actual y muestra de la misma pareja con igual V1. Se elige el primer plazo todavía pendiente '
            'con porcentaje estrictamente superior al 90%: V1–V2 consecutivas, +3, +4, +5 o restantes, '
            'según corresponda. Un 90% exacto no cumple. No se usan plazos ya agotados ni posteriores al sexto '
            'encuentro o al total efectivo tras cancelaciones.</p>'
            '<p class="section-subtitle">Si el último partido fue victoria, solo se incluye cuando V1–V2 '
            'consecutivas supera el 50% con muestra disponible, y se marca con * al inicio. '
            'Con 50% exacto, inferior o sin muestra, se excluye ese caso. Si el último fue empate o derrota, '
            'no se aplica este filtro.</p>'
            '<p class="section-subtitle">Hasta cinco apuestas. Se utiliza el tramo final de 5, 10, 20, 40, 80: '
            'si quedan tres son 20, 40, 80; si quedan dos, 40, 80; si queda una, 80. '
            '[n] es el próximo partido y el importe corresponde al primer paso pendiente. '
            'En Eadriatic se admiten candidatos sin calendario si los resultados registrados permiten identificar la primera victoria y el plazo pendiente; revisa manualmente los resultados actuales. Por defecto se muestran candidatos con n &ge;10. El check permite incluir muestras de 5 a 9 en naranja; con n &lt;5 no se muestran. Se muestran el porcentaje y la muestra del plazo elegido y tambien hasta el partido 6, aunque este ultimo no supere el 90% o tenga una muestra menor. Si falta muestra se indica. Los horarios publicados se muestran hasta el sexto partido, o hasta el total efectivo tras cancelaciones; se indican los que faltan. El importe sigue correspondiendo al plazo seleccionado, no a los horarios adicionales. '
            'Son las frecuencias ancladas a V1 de la tabla anterior; no se recalculan según los resultados posteriores de SEC.</p>'
            + '<label><input type="checkbox" id="repeat-show-small-samples"> Mostrar candidatos con 5 &le; n &lt; 10 (en naranja)</label>'
            + '<style>#first-win-window-candidates .candidate-list > span {display:block;} #first-win-window-candidates .repeat-low-sample {color:#9a3412;background:#ffedd5;} '
            '#first-win-window-candidates [hidden], #first-win-window-candidates .candidate-list > span[hidden] {display:none;}</style>'
            + ('<pre class="candidate-list">' + ''.join(lines) + '</pre>' if lines
               else '<p>No hay candidatos con un plazo pendiente superior al 90% que cumplan los requisitos.</p>')
            + '<p id="repeat-candidates-empty" hidden>No hay candidatos con n &ge; 10. Activa el check para ver muestras de 5 a 9.</p>'
            + '</section><script>'
            + (BASE / 'web_tracker' / 'first_win_candidate_filter.js').read_text(encoding='utf-8')
            + '</script>')


def render_repeat_candidates(data):
    excluded = {tuple(item) for item in data.get('h2h_exclusions', [])}
    bettable = {tuple(item) for item in data.get('bettable_keys', [])}
    selected = {}
    for league, payload in data.get('leagues', {}).items():
        for group in payload.get('groups', []):
            for player in group.get('recent_h2h', {}).get('players', []):
                for rival in player.get('rivals', []):
                    a, b = player['player'], rival['rival']
                    identity = (league, name_key(a), name_key(b))
                    if identity in excluded or not new_table_pair_allowed(data, league, a, b):
                        continue
                    if 'bettable_keys' in data and (identity[:2] not in bettable or (league, identity[2]) not in bettable):
                        continue
                    result = repeat_candidate(rival, league, data.get('six_match_stats', {}).get('minimum_prior', 20))
                    if result:
                        order, stars, line = result
                        selected[identity] = (order, f'{stars}{league} {a} - {b} {line}')
    lines = [line for _, line in sorted(selected.values())]
    return ('<section class="dashboard-section" id="repeat-candidates">'
            '<h2>Candidatos a 3 partidos · repetir victoria</h2>'
            '<p class="section-subtitle">Parejas de Repetir victoria con al menos tres partidos disputados '
            'y alguno pendiente hasta completar seis. '
            'Media de V% y V%20 superior al 40% (ambos porcentajes previos a SEC) y V≤6 ≥85% '
            'en la muestra ampliada de la pareja. Si falta V%20 o muestra de V≤6, no se incluye. '
            'Un * si V% o V%20 es inferior al 40%; otro * si V≤6 está entre 85% y 90%, incluidos. '
            'Las marcas se acumulan al inicio de la línea y no indican coincidencia con otras listas. '
            'Siguiente encuentro e importe: [4] 20, [5] 40 o [6] 80. Horarios de Madrid, sin fecha.</p>'
            + ('<pre class="candidate-list">' + text('\n'.join(lines)) + '</pre>' if lines
               else '<p>No hay candidatos que cumplan estos criterios con horarios publicados.</p>')
            + '</section>')


def render_team_statistics(stats):
    stats = stats or dict(schema_version=1, players=[], teams=[], matches=[], unique_matches=0,
                          first_date=None, last_date=None)
    payload = json.dumps(stats, ensure_ascii=True, separators=(',', ':')).replace('<', r'\u003c')
    return (
        '<section class="dashboard-section" id="team-statistics"><details open>'
        '<summary><h2>Estadísticas por jugadores y equipos</h2></summary>'
        '<p class="section-subtitle">Selecciona un jugador y su equipo para consultar sus totales. '
        'Cada partido se guarda una sola vez y se interpreta desde el jugador seleccionado: '
        'no se suman las dos direcciones A–B y B–A. Solo se incluyen resultados finalizados con '
        'ambos equipos registrados; la cobertura del histórico puede ser parcial. Fechas de Madrid.</p>'
        '<div class="upcoming-filters">'
        '<label>Liga <select id="team-stats-league"><option value="">Todas las ligas</option>'
        '<option>GT</option><option>EADRIATIC</option></select></label>'
        '<label>Jugador <select id="team-stats-player"><option value="">Selecciona un jugador</option></select></label>'
        '<label>Equipo del jugador <select id="team-stats-team"><option value="">Todos sus equipos</option></select></label>'
        '<label>Rival <select id="team-stats-rival"><option value="">Todos los rivales</option></select></label>'
        '<label>Equipo rival <select id="team-stats-rival-team"><option value="">Todos los equipos rivales</option></select></label>'
        '<label>Agrupar por <select id="team-stats-group"><option value="both">Rival + equipo rival</option>'
        '<option value="rival">Jugador rival</option><option value="team">Equipo rival</option></select></label>'
        '<label>Desde <input type="date" id="team-stats-from"></label>'
        '<label>Hasta <input type="date" id="team-stats-to"></label>'
        '<label>Mínimo de partidos por fila <input type="number" min="1" value="1" id="team-stats-minimum"></label>'
        '<label>Ordenar por <select id="team-stats-sort"><option value="played">Más partidos</option>'
        '<option value="win-desc">Mayor V%</option><option value="win-asc">Menor V%</option>'
        '<option value="gap">Mayor diferencia V−D</option></select></label>'
        '<button type="button" id="team-stats-reset">Restablecer filtros</button></div>'
        f'<p id="team-stats-summary" role="status">{stats["unique_matches"]} partidos únicos disponibles. Selecciona un jugador.</p>'
        '<p class="section-subtitle">Cada fila se desglosa por el equipo del jugador seleccionado. Los totales corresponden a todos los partidos de la selección. '
        'El mínimo de partidos solo oculta agrupaciones pequeñas; no cambia esos totales.</p>'
        '<div id="team-stats-table" class="table-wrap"></div>'
        '<noscript>Activa JavaScript para filtrar y agrupar estas estadísticas.</noscript>'
        f'<script type="application/json" id="team-stats-data">{payload}</script>'
        '</details></section><script>'
        + (BASE / 'web_tracker' / 'team_statistics.js').read_text(encoding='utf-8') + '</script>'
    )


def recent_h2h_row_class(rival, minimum_gap=-10, inclusive=False):
    pct = rival["historical_win_pct"]
    total = rival.get("historical_played", 0)
    if total <= 20:
        return ""
    if total and "historical_wins" in rival and "historical_losses" in rival:
        if (rival["historical_wins"] - rival["historical_losses"]) * 100 < minimum_gap * total:
            return ""
    if rival["wins"] == 0:
        if pct > 35 or (inclusive and pct == 35):
            return "recent-h2h-green"
    return ""


def next_group_match_label(rival):
    if not rival.get("next_match"):
        estimates = rival.get('inferred_pair', {}).get('estimated_fixtures', [])
        if estimates:
            stamp = datetime.fromisoformat(estimates[0]['timestamp']).astimezone(ZoneInfo('Europe/Madrid'))
            return stamp.strftime('%d/%m %H:%M') + ' \u00b7 Estimado, pendiente de resultado'
        return "Sin programar"
    label = datetime.fromisoformat(rival["next_match"]).astimezone(ZoneInfo("Europe/Madrid")).strftime("%d/%m %H:%M")
    return label + (" · Iniciado" if rival.get("match_started") else "")


def render_recent_group_h2h(group):
    recent = group.get("recent_h2h")
    if recent is None:
        return ""
    blocks = []
    for player in recent["players"]:
        row_classes = [recent_h2h_row_class(rival, recent.get("minimum_gap", -10)) for rival in player["rivals"]]
        rows = [
            [rival["rival"], rival["played"], rival["wins"], rival["draws"],
             rival["losses"], fmt_pct(rival["historical_win_pct"]) if rival["historical_played"] else "—",
             rival["sequence"] or "Sin partidos",
             next_group_match_label(rival)]
            for rival in player["rivals"]
        ]
        blocks.append(
            '<details open><summary>' + text(player["player"]) + '</summary>'
            + render_table(["Rival", "Partidos (8h)", "V", "E", "D", "V% (total)", "Secuencia (8h)", "Próximo partido"],
                           rows, numeric_columns={1, 2, 3, 4, 5}, row_classes=row_classes)
            + '</details>'
        )
    return (
        '<h3>Frente a frente · últimas 8 horas</h3>'
        '<p class="section-subtitle">V = victoria · E = empate · D = derrota. '
        'Secuencia de más antiguo a más reciente, desde la perspectiva del jugador. '
        'V% usa el mismo histórico acumulado entre ambos jugadores que Head to Head.</p>'
        + metadata_badge("Desde", recent["start"])
        + metadata_badge("Hasta", recent["end"])
        + ''.join(blocks)
    )


def render_extra_details(group):
    return (
        '<div class="card-section">'
        "<h3>JSON Details</h3>"
        '<div class="badge-row" style="margin-top: 10px">'
        f'{metadata_badge("Target", ", ".join(group.get("target", [])))}'
        f'{metadata_badge("H2H Keys", ", ".join(group.get("h2h_keys", [])))}'
        f'{metadata_badge("Legacy Target", group.get("target_repr", ""))}'
        "</div>"
        "</div>"
    )


def render_table(headers, rows, numeric_columns=None, seq_columns=None, row_classes=None, cell_notes=None, header_titles=None, cell_variants=None, cell_filtered_variants=None):
    numeric_columns = numeric_columns or set()
    seq_columns = seq_columns or set()

    header_html = "".join(
        f'<th><abbr title="{text(header_titles[index])}">{text(header)}</abbr></th>'
        if header_titles and index in header_titles else f"<th>{text(header)}</th>"
        for index, header in enumerate(headers)
    )
    row_html = []

    for row_index, row in enumerate(rows):
        cells = []

        for index, value in enumerate(row):
            classes = []

            if index in numeric_columns:
                classes.append("num")

            if index in seq_columns:
                classes.append("seq")

            class_attr = f' class="{" ".join(classes)}"' if classes else ""
            content = text(value)
            note = (cell_notes or {}).get((row_index, index))
            if note:
                content = (
                    f'<details class="player-result"><summary>{content}'
                    f'<span class="player-result-note">{text(note)}</span></summary></details>'
                )
            variant = (cell_variants or {}).get((row_index, index))
            variant_attr = (f' data-original="{text(value)}" data-alternative="{text(variant)}"'
                            if variant is not None else '')
            if (row_index, index) in (cell_filtered_variants or {}):
                variant_attr += f' data-filtered="{text(cell_filtered_variants[(row_index, index)])}"'
            cells.append(f"<td{class_attr}{variant_attr}>{content}</td>")

        row_class = row_classes[row_index] if row_classes and row_index < len(row_classes) else ""
        class_attr = f' class="{text(row_class)}"' if row_class else ""
        row_html.append(f"<tr{class_attr}>{''.join(cells)}</tr>")

    return (
        '<div class="table-wrap">'
        "<table>"
        f"<thead><tr>{header_html}</tr></thead>"
        f"<tbody>{''.join(row_html)}</tbody>"
        "</table>"
        "</div>"
    )


def write_html(html):
    DOCS_DIR.mkdir(exist_ok=True)

    with open(DOCS_DIR / "index.html", "w", encoding="utf-8") as f:
        f.write(html)


def main():
    group_analysis = load_group_analysis()
    group_analysis["h2h_exclusions"] = sorted(load_h2h_exclusions(TRACKED_PLAYERS_FILE))
    group_analysis["h2h_min_gap"] = load_h2h_min_gap(TRACKED_PLAYERS_FILE)
    tracked_players = load_tracked_players(TRACKED_PLAYERS_FILE)
    group_analysis['bettable_keys'] = sorted(bettable_player_keys(tracked_players))
    records = load_all_history()
    excluded_keys = excluded_player_keys(tracked_players)
    group_analysis['excluded_player_keys'] = sorted(excluded_keys)
    statistics_records = new_statistics_records(records, excluded_keys)
    current_streaks = load_current_streaks(tracked_players, records)
    reference_time = datetime.now(timezone.utc)
    latest = max((stamp for r in records if r.get("league") == "EADRIATIC"
                  and r.get("result") in {"V", "E", "D"}
                  and (stamp := _record_time(r)) and stamp <= reference_time), default=None)
    if latest:
        group_analysis["last_eadriatic"] = latest.astimezone(ZoneInfo("Europe/Madrid")).strftime("%d/%m/%Y %H:%M")
    group_analysis['team_stats'] = calculate_team_stats(statistics_records, reference_time)
    schedule = load_schedule()
    group_analysis['draw_time_blocks'] = build_draw_time_blocks(group_analysis, statistics_records, reference_time, schedule)
    attach_recent_group_h2h(group_analysis, records, reference_time, schedule,
                            load_daily_pair_sequences(BASE, reference_time))
    snapshot = calculate_operational_snapshot(
        records, tracked_players, reference_time=reference_time,
        excluded_keys=excluded_keys,
    )
    current_streaks_v2 = build_current_streaks_v2_payload(snapshot, reference_time=reference_time)
    html = render_page(
        group_analysis, current_streaks, current_streaks_v2, schedule,
    )

    write_html(html)

    print("HTML generado")


if __name__ == "__main__":
    main()
