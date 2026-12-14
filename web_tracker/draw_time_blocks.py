"""Draw rates for completed and upcoming matches in configured groups."""

from collections import defaultdict, deque
from itertools import combinations, groupby
import json
from pathlib import Path

from current_streaks_v2 import MADRID, _record_time
from match_history import name_key
from web_tracker.upcoming_matches import upcoming_fixtures


def build_draw_time_blocks(data, records, reference, schedule=None):
    eligible_pairs = set()
    excluded = {tuple(key) for key in data.get('excluded_player_keys', [])}
    for league, payload in data.get('leagues', {}).items():
        for group in payload.get('groups', []):
            players = sorted({name_key(player) for player in group.get('target', [])
                              if (league, name_key(player)) not in excluded})
            eligible_pairs.update((league, a, b) for a, b in combinations(players, 2))
    if not eligible_pairs:
        return {}

    matches = {}
    for row in records:
        stamp = _record_time(row)
        if stamp is None or stamp > reference or row.get('result') not in {'V', 'E', 'D'}:
            continue
        league = row['league']
        a, b = sorted((row['player_key'], row['rival_key']))
        matches.setdefault((stamp, league, a, b), row)

    played = defaultdict(int)
    draws = defaultdict(int)
    recent = defaultdict(lambda: deque(maxlen=20))
    days = defaultdict(list)

    def rates(key):
        window = recent[key]
        return [draws[key], played[key], sum(window), len(window)]

    def add_match(stamp, pair, players, **result):
        local = stamp.astimezone(MADRID)
        offset = local.minute % 15
        slot = local.replace(minute=local.minute - offset)
        days[local.date().isoformat()].append({
            'time': local.strftime('%H:%M'),
            'slot': slot.strftime('%H:%M') if offset <= 5 else None,
            'league': pair[0],
            'players': players,
            'rates': rates(pair),
            **result,
        })

    scheduled = {}
    for fixture in upcoming_fixtures(schedule or {}, reference, include_started=True):
        a, b = fixture['player'], fixture['rival']
        pair = (fixture['league'], *sorted((name_key(a), name_key(b))))
        key = (fixture['timestamp'], *pair)
        if pair in eligible_pairs and key not in matches:
            scheduled.setdefault(key, [a, b])

    for stamp, simultaneous in groupby(sorted(matches.keys() | scheduled.keys()), key=lambda key: key[0]):
        updates = []
        for key in simultaneous:
            _, league, a, b = key
            pair = (league, a, b)
            if key in scheduled:
                add_match(stamp, pair, scheduled[key], kickoff=int(stamp.timestamp() * 1000))
                continue
            row = matches[key]
            is_draw = row['result'] == 'E'
            if pair in eligible_pairs:
                score = [row['home_score'], row['away_score']]
                if row.get('home_away') == 'away':
                    score.reverse()
                add_match(stamp, pair, [row['player'], row['rival']], score=score, draw=is_draw)
                updates.append((pair, is_draw))
        # A match at the same recorded kickoff cannot contribute to another's rates.
        for key, is_draw in updates:
            played[key] += 1
            draws[key] += is_draw
            recent[key].append(is_draw)

    return dict(days)


def render_match_table(kind, title, empty_message):
    completed = kind == 'completed'
    return (
        f'<div class="draw-block-{kind}"><h3>{title}</h3>'
        f'<p class="draw-block-empty" hidden>{empty_message}</p>'
        '<div class="table-wrap" hidden><table><thead><tr>'
        '<th scope="col">Inicio</th><th scope="col">Liga</th><th scope="col">Jugadores</th>'
        '<th scope="col">E% cara a cara histórico</th><th scope="col">E% últimos 20 cara a cara</th>'
        '<th scope="col" title="Media al 50 % del histórico y de los últimos 20 cara a cara. '
        '* Solo histórico si hay menos de 20 enfrentamientos">E% medio</th>'
        + ('<th scope="col">Resultado</th>' if completed else '<th scope="col">Estado</th>')
        + '</tr></thead><tbody></tbody></table></div></div>'
    )


def render_draw_time_blocks(days):
    payload = json.dumps(days, ensure_ascii=True, separators=(',', ':')).replace('<', r'\u003c')
    return (
        '<section class="dashboard-section" id="draw-time-blocks">'
        '<details class="match-panel draw-block-stats" open><summary><h2>Primer acierto por turno</h2></summary>'
        '<div class="match-panel-body"><p class="draw-block-stats-total"></p><div class="table-wrap"><table>'
        '<thead><tr><th scope="col">Franja elegible del primer acierto</th>'
        '<th scope="col">Turnos</th><th scope="col">% de turnos elegibles</th></tr></thead>'
        '<tbody></tbody></table></div></div></details>'
        '<details class="match-panel"><summary><h2>Empates por franja de inicio</h2></summary>'
        '<div class="match-panel-body">'
        '<p class="section-subtitle">Partidos entre jugadores del mismo grupo configurado. '
        'Horas de Madrid. Cada franja reúne los inicios del cuarto de hora y hasta cinco minutos después. '
        'Los porcentajes se calculan con los enfrentamientos anteriores de la misma pareja, '
        'en todo el histórico registrado y en sus últimos 20 cara a cara. '
        'Los pendientes proceden del calendario publicado.</p>'
        '<p class="section-subtitle">Solo se muestran franjas cuyo E% medio máximo supera el 25 %. '
        'Se resaltan los partidos con ese máximo. '
        'Azul si está pendiente, verde si empató y rojo si no empató.</p>'
        '<div class="upcoming-filters"><label>Fecha <select class="draw-block-date"></select></label>'
        '<label>Liga <select class="draw-block-league"><option value="">Todas</option>'
        '<option value="GT">GT</option><option value="EADRIATIC">Eadriatic</option></select></label></div>'
        '<div class="draw-block-list" hidden><label for="draw-block-text">Próximos partidos destacados</label>'
        '<textarea id="draw-block-text" rows="5" readonly style="display:block;width:100%"></textarea></div>'
        + render_match_table('pending', 'Partidos sin resultado', 'No hay franjas sin resultado que superen el umbral para esta selección.')
        + render_match_table('completed', 'Partidos disputados', 'No hay franjas disputadas que superen el umbral para esta selección.')
        + '</div></details>'
        '<style>#draw-time-blocks .draw-block-heading th {background:#e8eef5;text-align:left} '
        '#draw-time-blocks .draw-block-top-pending > td {background:#dbeafe;color:#1e3a8a}'
        '#draw-time-blocks .draw-block-top-draw > td {background:#dcfce7;color:#14532d}'
        '#draw-time-blocks .draw-block-top-miss > td {background:#fee2e2;color:#7f1d1d}</style>'
        f'<script type="application/json">{payload}</script></section>'
        '<script>' + Path(__file__).with_suffix('.js').read_text(encoding='utf-8') + '</script>'
    )
