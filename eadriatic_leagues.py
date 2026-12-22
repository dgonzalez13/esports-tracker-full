import os
import time
import re
import pandas as pd
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import unicodedata
from bs4 import BeautifulSoup
import requests
from pathlib import Path

from eadriatic_names import normalize_row, display_name
from match_history import (
    SCHEMA_VERSION,
    clean_name,
    name_key,
    perspective_id,
    result_pair,
    update_history,
    validate_perspective_pair,
)

BASE = Path(__file__).resolve().parent

OUTPUT_DIR = BASE / "eadriatic" / "data"
MATCH_HISTORY_FILE = OUTPUT_DIR / "match_history.jsonl"
EADRIATIC_URL = "https://eadriaticleague2.leaguerepublic.com/index.html"
EADRIATIC_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/137.0 Safari/537.36"
    )
}


def calendar_form(html):
    form = BeautifulSoup(html, "html.parser").select_one("form.match-hub-league-home-form")
    if form is None:
        raise ValueError("No LeagueRepublic date selector")
    return {x["name"]: x.get("value", "") for x in form.select("input[type=hidden][name]")}


def request_day(session, html, day):
    data = calendar_form(html)
    data["leaguePageContent.imhpc.filterDateCode"] = day.strftime("year%Y_month%m_day%d")
    response = session.post(EADRIATIC_URL, data=data, timeout=30,
                            headers={"Cache-Control": "no-cache"})
    response.raise_for_status()
    return response.text


def calendar_dates(html):
    soup = BeautifulSoup(html, "html.parser")
    return {datetime.strptime(b["value"], "year%Y_month%m_day%d").date()
            for b in soup.select("form.match-hub-league-home-form button[value^=year]")
            if re.fullmatch(r"year\d{4}_month\d{2}_day\d{2}", b["value"])}


SEASON_FIELD = "leaguePageContent.imhpc.filterOuterSeasonID"
SEASON_MENU = f'form[action="/index-set.html"] select[name="{SEASON_FIELD}"]'


def select_season(session, value):
    for _ in range(3):
        time.sleep(1)
        response = session.post(EADRIATIC_URL.replace("/index.html", "/index-set.html"),
                                data={SEASON_FIELD: value}, timeout=30)
        response.raise_for_status()
        active = BeautifulSoup(response.text, "html.parser").select_one(SEASON_MENU + " option[selected]")
        if active and active.get("value") == value:
            return response.text
    return None


def season_pages(session, days):
    """Select the actual season via the public form, retaining its session for date changes."""
    response = session.get(EADRIATIC_URL, timeout=30)
    response.raise_for_status()
    html = response.text
    menu = BeautifulSoup(html, "html.parser").select_one(SEASON_MENU)
    if not menu:
        yield html, days, None
        return
    selected = menu.select_one("option[selected]")
    current = selected.get("value") if selected else None
    options = [o for o in menu.select("option[value]") if o["value"].isdigit()]
    pending = set(days)
    for option in reversed(options):
        if not pending:
            break
        if current != option["value"]:
            html = select_season(session, option["value"])
            if not html:
                current = None
                print("Season selection not confirmed:", option.get_text(strip=True))
                continue
            current = option["value"]
        available = calendar_dates(html)
        if not available:
            continue
        matching = pending & available
        print("LeagueRepublic:", option.get_text(strip=True), min(available), max(available))
        if matching:
            yield html, matching, current
            # The first day can also contain matches from the previous season.
            pending -= matching - {min(available)}
        if pending and min(pending) > max(available):
            break


def fetch_eadriatic_html():
    """Only return a match hub that contains today's Madrid kickoffs."""
    today = datetime.now(ZoneInfo("Europe/Madrid")).date()
    with requests.Session() as session:
        session.headers.update(EADRIATIC_HEADERS)
        for html, _, season in season_pages(session, {today}):
            for attempt in range(3):
                if attempt:
                    time.sleep(1)
                    if season and today not in calendar_dates(html):
                        html = select_season(session, season) or html
                    html = request_day(session, html, today)
                rows = parse_history_records(html, "calendar_check", include_scheduled=True)
                if any(row["timestamp"][:10] == str(today) for row in rows):
                    return html
        raise ValueError(f"LeagueRepublic did not return {today}, refusing stale page")


# -------------------------
# EXTRAER JUGADOR (ROBUSTO)
# -------------------------
def _raw_player(name):
    """
    Solo acepta:
    Equipo (Jugador)

    Ignora:
    Jugador (Equipo Esport)
    """

    if "(" not in name or ")" not in name:
        return None

    inside = name.split("(")[1].replace(")", "").strip()

    # Si dentro pone "esport", es el formato duplicado
    if "esport" in inside.lower():
        return None

    return inside


def extract_player(name):
    raw = _raw_player(name)
    return display_name(raw) if raw else None


# -------------------------
# RACHA ACTUAL SIN EMPATAR
# -------------------------
def current_no_draw_streak(seq):

    streak = 0

    for c in reversed(seq):

        if c == "E":
            break

        streak += 1

    return streak
    

# -------------------------
# PARSE HTML
# -------------------------
def parse_matches(html):
    soup = BeautifulSoup(html, "html.parser")

    matches = []
    seen_ids = set()

    rows = soup.select("tr[data-match-href]")
    
    print("Rows HTML:", len(rows))

    for row in rows:
    
        match_id = row.get("data-match-href")

        if match_id in seen_ids:
            continue

        seen_ids.add(match_id)   
    
        cols = row.find_all("td")

        if len(cols) < 3:
            continue

        try:
            raw_p1 = cols[0].get_text(strip=True)
            raw_p2 = cols[2].get_text(strip=True)

            p1 = extract_player(raw_p1)
            p2 = extract_player(raw_p2)

            # ignorar filas inválidas
            if not p1 or not p2:
                continue

            score_text = cols[1].get_text(" ", strip=True)

            m = re.search(r"(\d+)\s*-\s*(\d+)", score_text)
            if not m:
                continue

            s1 = int(m.group(1))
            s2 = int(m.group(2))

            matches.append((p1, s1, s2, p2))

        except:
            continue

    print("Matches únicos:", len(matches))
    
    return matches



def _split_group_heading(label):
    """Return block label and raw date text, accepting 4- or 3-digit years."""
    normalized = unicodedata.normalize("NFKC", label).strip()
    match = re.match(r"^(.*?)(\d{2}\.\d{2}\.\d{3,4})$", normalized)
    if not match:
        return None
    return match.group(1).strip(), match.group(2)


def _parse_complete_date(raw_date):
    if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", raw_date or ""):
        return None
    try:
        return datetime.strptime(raw_date, "%d.%m.%Y").date()
    except ValueError:
        return None


def _round_number(block_label):
    match = re.search(r"\bR(\d+)\b", block_label or "")
    return int(match.group(1)) if match else None


def _block_metadata(soup):
    """Collect fixture blocks and safely recover malformed dates/overnight rollovers."""
    blocks = []
    current = None

    for element in soup.find_all(["span", "tr"]):
        classes = element.get("class", [])
        if element.name == "span" and "fg-heading" in classes:
            split = _split_group_heading(element.get_text(strip=True))
            current = {
                "element_id": id(element),
                "raw_label": element.get_text(strip=True),
                "block_label": split[0] if split else None,
                "raw_date": split[1] if split else None,
                "match_date": _parse_complete_date(split[1]) if split else None,
                "times": [],
            }
            blocks.append(current)
            continue
        if element.name == "span" and "time-heading" in classes and current is not None:
            value = element.get_text(strip=True)
            if re.fullmatch(r"\d{2}:\d{2}", value):
                current["times"].append(datetime.strptime(value, "%H:%M").time())

    # Recover a three-digit year only from adjacent complete dates with the same prefix.
    for index, block in enumerate(blocks):
        raw_date = block["raw_date"]
        if block["match_date"] is not None or not re.fullmatch(r"\d{2}\.\d{2}\.\d{3}", raw_date or ""):
            continue

        candidates = []
        for neighbour_index in (index - 1, index + 1):
            if not 0 <= neighbour_index < len(blocks):
                continue
            neighbour_date = blocks[neighbour_index]["match_date"]
            if neighbour_date is None:
                continue
            candidate_text = neighbour_date.strftime("%d.%m.%Y")
            if candidate_text.startswith(raw_date):
                candidates.append(neighbour_date)

        unique_candidates = set(candidates)
        if len(unique_candidates) == 1:
            block["match_date"] = unique_candidates.pop()
            print(
                "WARNING: Recovered truncated EADRIATIC block date: "
                f"{raw_date} -> {block['match_date'].strftime('%d.%m.%Y')}"
            )

    # Some LeagueRepublic fixture blocks keep the date on which the round started,
    # even though their 00:xx/01:xx matches belong to the following calendar day.
    # Infer this only when consecutive rounds join chronologically within 8 hours.
    max_gap_seconds = 8 * 60 * 60
    for index in range(len(blocks) - 2, -1, -1):
        block = blocks[index]
        next_block = blocks[index + 1]
        if (
            block["match_date"] is None
            or next_block["match_date"] is None
            or not block["times"]
            or not next_block["times"]
        ):
            continue

        current_round = _round_number(block["block_label"])
        next_round = _round_number(next_block["block_label"])
        if current_round is None or next_round is None or next_round != current_round + 1:
            continue

        current_first = datetime.combine(block["match_date"], min(block["times"]))
        next_first = datetime.combine(next_block["match_date"], min(next_block["times"]))

        shifted_first = current_first + timedelta(days=1)
        shifted_gap = (next_first - shifted_first).total_seconds()

        if (
            next_block["match_date"] == block["match_date"] + timedelta(days=1)
            and 0 <= shifted_gap <= max_gap_seconds
        ):
            old_date = block["match_date"]
            block["match_date"] = old_date + timedelta(days=1)
            print(
                "WARNING: Recovered EADRIATIC midnight rollover: "
                f"{block['block_label']} {old_date.isoformat()} -> "
                f"{block['match_date'].isoformat()}"
            )

    return blocks


def _parse_group_heading(label, resolved_date=None):
    split = _split_group_heading(label)
    if not split:
        return None

    block_label, raw_date = split
    match_date = resolved_date or _parse_complete_date(raw_date)
    if match_date is None:
        return None

    detail = re.match(r"^(.*?)\s+R(\d+)\((.*?)\)$", block_label)
    if detail:
        round_name = f"{detail.group(1).strip()} R{detail.group(2)}"
        competition = detail.group(3).strip()
    else:
        round_name = block_label
        competition = None

    group_part = unicodedata.normalize("NFKC", block_label).casefold()
    group_part = re.sub(r"[^\w]+", "-", group_part, flags=re.UNICODE).strip("-")
    return {
        "match_date": match_date,
        "round": round_name,
        "competition": competition,
        "group_key": f"eadriatic:{group_part}:{match_date.isoformat()}",
    }


def _season_results(soup):
    """Use the independent season table only to corroborate dated round rows."""
    field = soup.select_one('form.match-hub-league-home-form input[name="leaguePageContent.imhpc.previousFilterDateCode"]')
    try:
        selected = datetime.strptime(field["value"], "year%Y_month%m_day%d").date()
    except (TypeError, KeyError, ValueError):
        return None, set()
    results = set()
    active, clock = False, None
    for node in soup.select("span.fg-heading, span.time-heading, tr[data-match-href]"):
        if "fg-heading" in node.get("class", []):
            active = bool(re.fullmatch(r"FC\d+ SEASON \d+", node.get_text(strip=True), re.I))
            clock = None
        elif active and "time-heading" in node.get("class", []):
            clock = node.get_text(strip=True)
        elif active and clock:
            cells = node.find_all("td")
            if len(cells) < 3:
                continue
            score = re.match(r"(\d+)\s*-\s*(\d+)", cells[1].get_text(strip=True))
            if score:
                players = [name_key(cells[i].get_text(strip=True).split("(")[0].strip()) for i in (0, 2)]
                results.add((clock, *players, *map(int, score.groups())))
    return selected, results


def parse_history_records(html, source_file, collected_at=None, *, include_scheduled=False):
    """Extract results, optionally VS fixtures; times are inferred as Madrid time."""
    soup = BeautifulSoup(html, "html.parser")
    selected, season_results = _season_results(soup)
    block_dates = {
        block["element_id"]: block["match_date"]
        for block in _block_metadata(soup)
    }

    records = []
    seen_ids = set()
    current_block = None
    current_time = None
    block_order = -1
    row_order = 0

    for element in soup.find_all(["span", "tr"]):
        classes = element.get("class", [])
        if element.name == "span" and "fg-heading" in classes:
            block_order += 1
            current_block = _parse_group_heading(
                element.get_text(strip=True),
                resolved_date=block_dates.get(id(element)),
            )
            current_time = None
            row_order = 0
            continue
        if element.name == "span" and "time-heading" in classes:
            current_time = element.get_text(strip=True)
            continue
        if element.name != "tr" or not element.get("data-match-href"):
            continue

        source_row_order = row_order
        row_order += 1
        if current_block is None or not re.fullmatch(r"\d{2}:\d{2}", current_time or ""):
            continue

        href = element.get("data-match-href", "")
        id_match = re.fullmatch(r"/match/(\d+)\.html", href)
        cols = element.find_all("td")
        if not id_match or len(cols) < 3:
            continue

        score_match = re.search(r"(\d+)\s*-\s*(\d+)", cols[1].get_text(" ", strip=True))
        if not score_match and not (include_scheduled and cols[1].get_text(strip=True).upper() == "VS"):
            continue

        try:
            home_player = clean_name(_raw_player(cols[0].get_text(strip=True)))
            away_player = clean_name(_raw_player(cols[2].get_text(strip=True)))
        except (TypeError, ValueError):
            continue

        native_id = id_match.group(1)
        match_id = f"eadriatic:{native_id}"
        if match_id in seen_ids:
            continue
        seen_ids.add(match_id)

        home_score, away_score = map(int, score_match.groups()) if score_match else (None, None)
        day = current_block["match_date"]
        if (selected and abs((selected - day).days) == 1
                and (current_time, name_key(home_player), name_key(away_player),
                     home_score, away_score) in season_results):
            day = selected
        local_timestamp = datetime.combine(
            day,
            datetime.strptime(current_time, "%H:%M").time(),
            tzinfo=ZoneInfo("Europe/Madrid"),
        )
        timestamp = local_timestamp.isoformat(timespec="minutes")
        timestamp_utc = local_timestamp.astimezone(ZoneInfo("UTC")).isoformat(
            timespec="minutes"
        ).replace("+00:00", "Z")
        home_result, away_result = result_pair(home_score, away_score) if score_match else (None, None)

        common = {
            "schema_version": SCHEMA_VERSION,
            "league": "EADRIATIC",
            "match_id": match_id,
            "native_match_id": native_id,
            "timestamp": timestamp,
            "timestamp_utc": timestamp_utc,
            "timestamp_precision": "minute",
            "timezone": "Europe/Madrid",
            "timezone_inferred": True,
            "home_score": home_score,
            "away_score": away_score,
            "source_type": "eadriatic_html",
            "source_file": source_file,
            "data_quality": "inferred",
            "round": current_block["round"],
            "group_key": current_block["group_key"].rsplit(":", 1)[0] + ":" + day.isoformat(),
            "source_block_order": block_order,
            "source_row_order": source_row_order,
        }
        if current_block["competition"]:
            common["competition"] = current_block["competition"]
        if collected_at is not None:
            common["collected_at"] = collected_at

        pair = []
        teams = {
            side: clean_name(value) if value else None
            for side, value in (
                ('home', cols[0].get_text(' ', strip=True).rsplit('(', 1)[0].strip()),
                ('away', cols[2].get_text(' ', strip=True).rsplit('(', 1)[0].strip()))
        }
        for player, rival, home_away, result in (
            (home_player, away_player, "home", home_result),
            (away_player, home_player, "away", away_result),
        ):
            pair.append({
                **common,
                "perspective_id": perspective_id(match_id, player),
                "player": player,
                "player_key": name_key(player),
                "rival": rival,
                "rival_key": name_key(rival),
                "result": result,
                "home_away": home_away,
                "player_team": teams[home_away],
                "rival_team": teams['away' if home_away == 'home' else 'home'],
            })

        pair = [normalize_row(r) for r in pair]
        if score_match:
            validate_perspective_pair(pair)
        if include_scheduled:
            for record in pair:
                record["fixture_status"] = "finished" if score_match else "scheduled"
        records.extend(pair)

    return records


# -------------------------
# PROCESAR ESTADÍSTICAS
# -------------------------
def process(matches):
    stats = {}

    # orden cronológico (clave para secuencia)
    # matches = list(reversed(matches))

    for p1, s1, s2, p2 in matches:

        for p in [p1, p2]:
            if p not in stats:
                stats[p] = {
                    "W": 0, "D": 0, "L": 0,
                    "seq": [],
                    "vs": {}
                }

        # resultado
        if s1 > s2:
            res1, res2 = "V", "D"
            stats[p1]["W"] += 1
            stats[p2]["L"] += 1

        elif s1 < s2:
            res1, res2 = "D", "V"
            stats[p1]["L"] += 1
            stats[p2]["W"] += 1

        else:
            res1 = res2 = "E"
            stats[p1]["D"] += 1
            stats[p2]["D"] += 1

        stats[p1]["seq"].append(res1)
        stats[p2]["seq"].append(res2)

        # VS rivales
        for player, rival, res in [(p1, p2, res1), (p2, p1, res2)]:
            if rival not in stats[player]["vs"]:
                stats[player]["vs"][rival] = {"W": 0, "D": 0, "L": 0, "seq": []}

            key = "W" if res == "V" else "D" if res == "E" else "L"
            stats[player]["vs"][rival][key] += 1
            stats[player]["vs"][rival]["seq"].append(res)

    return stats


# -------------------------
# DATAFRAME + VS
# -------------------------
def build_df(stats):
    rows = []
    vs_text = {}

    for p, s in stats.items():
        played = s["W"] + s["D"] + s["L"]

        #seq = "".join(s["seq"]).rjust(25)
        seq = "".join(s["seq"])

        rows.append([
            p,
            s["W"], s["D"], s["L"],
            played,
            seq,
            current_no_draw_streak(seq)
        ])

        lines = []
        for rival, r in s["vs"].items():
            total = r["W"] + r["D"] + r["L"]
            if total == 0:
                continue

            w = round(r["W"] / total * 100, 1)
            d = round(r["D"] / total * 100, 1)
            l = round(r["L"] / total * 100, 1)

            h2h_seq = "".join(r["seq"])

            lines.append(f"{rival}: {total} ({w}%/{d}%/{l}%) [{h2h_seq}]")

        vs_text[p] = "\n".join(lines)

    df = pd.DataFrame(rows, columns=[
        "player", "W", "D", "L", "played", "seq", "current_streak"
    ])

    return df.sort_values("played", ascending=False), vs_text


# -------------------------
# GUARDAR TXT (FORMATO GT)
# -------------------------
def save_txt(df, vs_text, *, target_date=None, output_dir=None):
    output_dir = output_dir or OUTPUT_DIR
    os.makedirs(output_dir, exist_ok=True)

    today = target_date or datetime.now(ZoneInfo('Europe/Madrid'))
    filename = today.strftime("%Y%m%d") + "_eadriatic_player_stats.txt"
    path = os.path.join(output_dir, filename)

    with open(path, "w", encoding="utf-8") as f:
        f.write(f"ESTADÍSTICAS {today.strftime('%Y-%m-%d')}\n\n")

        #f.write(df.to_string(index=False))
        f.write(f"{'player':<12} {'W':>3} {'D':>3} {'L':>3} {'played':>6} {'stk':>4} seq\n")

        for _, row in df.iterrows():
            f.write(
                f"{row['player']:<12} "
                f"{row['W']:>3} "
                f"{row['D']:>3} "
                f"{row['L']:>3} "
                f"{row['played']:>6} "
                f"{row['current_streak']:>4} "
                f"{row['seq']}\n"
            )

        f.write("\n\nVS RIVALES\n")

        for player in df["player"]:
            f.write(f"\n{player}\n")
            f.write(vs_text[player] + "\n")

    print(f"\nGuardado en {path}")


# -------------------------
# MAIN
# -------------------------
def main(argv=None):
    import argparse
    import glob
    import json

    parser = argparse.ArgumentParser(description='Collect official Eadriatic results or import saved pages offline')
    parser.add_argument('--source', choices=('official', 'betsapi', 'bsportsfan'), default='official')
    parser.add_argument('--html', nargs='+', help='Saved HTML/MHTML files or wildcard patterns')
    parser.add_argument('--apply', action='store_true', help='Apply a saved-page import (default: preview only)')
    parser.add_argument('--export-dir', help='Export decoded HTML, normalized results and import summary')
    parser.add_argument('--history', default=str(MATCH_HISTORY_FILE), help='Destination JSONL history')
    parser.add_argument('--complete-day', action='append', default=[], metavar='YYYY-MM-DD',
                        help='Declare all pages of this Madrid date imported; rebuild its daily TXT')
    args = parser.parse_args(argv)
    if args.source != 'official':
        from eadriatic_saved_results import import_saved_results
        if not args.html:
            parser.error('--html is required for an offline import')
        paths = []
        for pattern in args.html:
            matches = sorted(glob.glob(pattern))
            if not matches:
                parser.error(f'No files match {pattern}')
            paths.extend(matches)
        summary = import_saved_results(list(dict.fromkeys(paths)), args.history,
                                       apply=args.apply, export_dir=args.export_dir,
                                       complete_days=args.complete_day)
        print(json.dumps(summary, ensure_ascii=True, indent=2))
        return summary
    if args.html or args.apply or args.export_dir or args.complete_day or args.history != str(MATCH_HISTORY_FILE):
        parser.error('Import options require --source betsapi or --source bsportsfan')
    print("Descargando HTML...")
    try:
        html = fetch_eadriatic_html()
    except (requests.RequestException, ValueError) as error:
        print("EADRIATIC: se conserva el historial.", error)
        return

    print(f"HTML descargado: {len(html):,} bytes")
    
    collected_at = datetime.now(ZoneInfo("Europe/Madrid"))
    backup_file = os.path.join(
        OUTPUT_DIR,
        collected_at.strftime("%Y%m%d") + "_eadriatic_downloaded.html"
    )

    with open(backup_file, "w", encoding="utf-8") as f:
        f.write(html)

    print("Parseando HTML...")

    history_records = parse_history_records(
        html,
        source_file=Path(backup_file).name,
        collected_at=collected_at.isoformat(timespec="seconds"),
    )
    
    from eadriatic_recovery import rebuild, local_day, select_new
    from match_history import load_records
    existing = load_records(MATCH_HISTORY_FILE)
    added, conflicts = select_new(existing, history_records)
    if conflicts:
        print("EADRIATIC conflicts:", conflicts)
    merged = update_history(MATCH_HISTORY_FILE, added) if added else existing
    today = collected_at.date()
    if not any(local_day(r) == today for r in history_records):
        print("Sin resultados oficiales de hoy. Se conserva el historial sin copiar otra fecha.")
    print(rebuild(merged, {today}, MATCH_HISTORY_FILE.parent))


if __name__ == "__main__":
    main()
