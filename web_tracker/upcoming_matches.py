"""Published fixtures for all players, filtered against the viewer's current time."""

from datetime import datetime, timezone
from html import escape
from zoneinfo import ZoneInfo


def upcoming_fixtures(schedule, reference, *, include_started=False):
    fixtures = {}
    for league, source in schedule.get("sources", {}).items():
        for row in source.get("records", []):
            status = row.get("fixture_status")
            if status not in {"scheduled", "unknown"} or row.get("result"):
                continue
            try:
                stamp = datetime.fromisoformat(row["timestamp_utc"].replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            player, rival = row.get("player"), row.get("rival")
            if (not player or not rival or (stamp < reference and not include_started)
                    or (status == "unknown" and (not include_started or stamp > reference))):
                continue
            identity = (league, row.get("match_id") or (
                stamp.isoformat(), tuple(sorted((player.casefold(), rival.casefold())))
            ))
            fixtures.setdefault(identity, {
                "league": league, "player": player, "rival": rival, "timestamp": stamp,
            })
    return sorted(fixtures.values(), key=lambda row: (
        row["timestamp"], row["league"], row["player"].casefold(), row["rival"].casefold(),
    ))


def upcoming_with_estimates(schedule, reference, estimated_pairs=()):
    rows = upcoming_fixtures(schedule, reference)
    published_pairs = {(row['league'], tuple(sorted((row['player'].casefold(), row['rival'].casefold()))))
                       for row in rows}
    seen = set()
    for pair in estimated_pairs or ():
        names = tuple(sorted((pair['player'].casefold(), pair['rival'].casefold())))
        if ('EADRIATIC', names) in published_pairs:
            continue
        for fixture in pair.get('estimated_fixtures', []):
            stamp = datetime.fromisoformat(fixture['timestamp'])
            if stamp < reference or (names, stamp) in seen:
                continue
            seen.add((names, stamp))
            rows.append(dict(league='EADRIATIC', player=pair['player'], rival=pair['rival'],
                             timestamp=stamp, estimated=True))
    return sorted(rows, key=lambda row: (row['timestamp'], row['league'], row['player'].casefold()))


def render_upcoming_matches(schedule, reference=None, estimated_pairs=()):
    reference = reference or datetime.now(timezone.utc)
    rows = []
    for row in upcoming_with_estimates(schedule, reference, estimated_pairs):
        local = row["timestamp"].astimezone(ZoneInfo("Europe/Madrid"))
        label = ' <span class="estimated-match-label">[Estimado]</span>' if row.get('estimated') else ''
        rows.append(
            f'<tr class="upcoming-match" data-start="{int(row["timestamp"].timestamp() * 1000)}" '
            f'data-league="{escape(row["league"])}" hidden>'
            f'<td><time datetime="{row["timestamp"].isoformat()}" title="{local:%d/%m/%Y %H:%M} (Madrid)">{local:%H:%M}</time></td>'
            f'<td>{escape(row["league"])}</td>'
            f'<td>{escape(row["player"])} <span class="upcoming-vs">vs</span> '
            f'{escape(row["rival"])}{label}</td></tr>'
        )
    updates = []
    for league in ("GT", "EADRIATIC"):
        source = schedule.get("sources", {}).get(league, {})
        try:
            stamp = datetime.fromisoformat(source["updated_at"].replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            updated = stamp.astimezone(ZoneInfo("Europe/Madrid")).strftime("%d/%m %H:%M")
        except (KeyError, TypeError, ValueError, AttributeError):
            updated = "sin actualización disponible"
        suffix = " (falló la última actualización)" if source.get("error") else ""
        updates.append(f"{league}: {updated}{suffix}")
    return (
        '<section class="dashboard-section" id="upcoming-matches">'
        '<details class="match-panel upcoming-panel">'
        '<summary><h2>Próximos partidos</h2></summary>'
        '<div class="match-panel-body">'
        '<p class="section-subtitle">Todos los jugadores · Horario de Madrid · Calendario publicado y horarios estimados de Eadriatic (marcados como [Estimado]); no en directo.</p>'
        '<div class="upcoming-filters"><label>Ventana <select id="upcoming-window">'
        '<option value="1">Próxima hora</option><option value="2">Próximas 2 horas</option>'
        '</select></label><label>Liga <select id="upcoming-league">'
        '<option value="">Todas las ligas</option><option value="GT">GT</option>'
        '<option value="EADRIATIC">EADRIATIC</option></select></label></div>'
        '<p id="upcoming-status" role="status"></p>'
        '<div class="table-wrap"><table class="upcoming-table" aria-label="Próximos partidos">'
        '<colgroup><col class="upcoming-time-col"><col class="upcoming-league-col"><col></colgroup>'
        '<thead><tr><th scope="col">Hora</th><th scope="col">Liga</th>'
        '<th scope="col">Partido</th></tr></thead><tbody>' + "".join(rows) + '</tbody></table></div>'
        '<p class="section-subtitle">Última actualización del calendario (Madrid): '
        + escape(" · ".join(updates)) + '</p>'
        '<noscript>Activa JavaScript para consultar los partidos de la próxima hora o las próximas 2 horas.</noscript>'
        '</div></details></section>' + SCRIPT
    )


SCRIPT = """<script>
(() => {
    const section = document.getElementById('upcoming-matches');
    const windowSelect = section.querySelector('#upcoming-window');
    const leagueSelect = section.querySelector('#upcoming-league');
    const rows = [...section.querySelectorAll('.upcoming-match')];
    function update() {
        const now = Date.now();
        const end = now + Number(windowSelect.value) * 3600000;
        let count = 0;
        for (const row of rows) {
            const start = Number(row.dataset.start);
            row.hidden = !(start >= now && start <= end &&
                (!leagueSelect.value || row.dataset.league === leagueSelect.value));
            if (!row.hidden) count++;
        }
        section.querySelector('#upcoming-status').textContent = count
            ? `${count} partido${count === 1 ? '' : 's'} en el calendario disponible.`
            : 'No hay partidos en el calendario disponible para esta ventana y liga.';
    }
    windowSelect.addEventListener('change', update);
    leagueSelect.addEventListener('change', update);
    section.querySelector('details').addEventListener('toggle', update);
    document.addEventListener('visibilitychange', update);
    update();
    setInterval(update, 30000);
})();
</script>"""
