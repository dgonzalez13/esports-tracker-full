"""Completed matches in configured groups with draw rates as of kickoff."""

from collections import defaultdict, deque
from itertools import combinations, groupby
import json
from pathlib import Path

from current_streaks_v2 import MADRID, _record_time
from match_history import name_key


def build_draw_time_blocks(data, records, reference):
    eligible_pairs = set()
    for league, payload in data.get('leagues', {}).items():
        for group in payload.get('groups', []):
            players = sorted({name_key(player) for player in group.get('target', [])})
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

    for stamp, simultaneous in groupby(sorted(matches), key=lambda key: key[0]):
        updates = []
        for key in simultaneous:
            _, league, a, b = key
            row = matches[key]
            is_draw = row['result'] == 'E'
            pair = (league, a, b)
            if pair in eligible_pairs:
                local = stamp.astimezone(MADRID)
                minutes_after_slot = local.minute % 15
                slot = local.replace(minute=local.minute - minutes_after_slot)
                score = [row['home_score'], row['away_score']]
                if row.get('home_away') == 'away':
                    score.reverse()
                days[local.date().isoformat()].append({
                    'time': local.strftime('%H:%M'),
                    'slot': slot.strftime('%H:%M') if minutes_after_slot <= 5 else None,
                    'league': league,
                    'players': [row['player'], row['rival']],
                    'score': score,
                    'draw': is_draw,
                    'rates': rates(pair),
                })
                updates.append((pair, is_draw))
        # A match at the same recorded kickoff cannot contribute to another's rates.
        for key, is_draw in updates:
            played[key] += 1
            draws[key] += is_draw
            recent[key].append(is_draw)
    return dict(days)


def render_draw_time_blocks(days):
    payload = json.dumps(days, ensure_ascii=True, separators=(',', ':')).replace('<', r'\u003c')
    return (
        '<section class="dashboard-section" id="draw-time-blocks">'
        '<details class="match-panel"><summary><h2>Empates por franja de inicio</h2></summary>'
        '<div class="match-panel-body">'
        '<p class="section-subtitle">Partidos finalizados entre jugadores del mismo grupo configurado. '
        'Horas de Madrid. Cada franja reúne los inicios del cuarto de hora y hasta cinco minutos después. '
        'Los porcentajes se calculan con los enfrentamientos anteriores de la misma pareja, '
        'en todo el histórico registrado y en sus últimos 20 cara a cara.</p>'
        '<div class="upcoming-filters"><label>Fecha <select class="draw-block-date"></select></label>'
        '<label>Liga <select class="draw-block-league"><option value="">Todas</option>'
        '<option value="GT">GT</option><option value="EADRIATIC">Eadriatic</option></select></label></div>'
        '<div class="table-wrap"><table><thead><tr>'
        '<th scope="col">Inicio</th><th scope="col">Liga</th><th scope="col">Jugadores</th>'
        '<th scope="col">E% cara a cara histórico</th><th scope="col">E% últimos 20 cara a cara</th>'
        '<th scope="col" title="Media al 50 % del histórico y de los últimos 20 cara a cara. '
        '* Solo histórico si hay menos de 20 enfrentamientos">E% medio</th>'
        '<th scope="col">Resultado</th></tr></thead><tbody></tbody></table></div>'
        '<p class="draw-block-empty" hidden>No hay partidos finalizados para esta selección.</p>'
        '</div></details>'
        '<style>#draw-time-blocks .draw-block-heading th {background:#e8eef5;text-align:left} '
        '#draw-time-blocks .draw-block-draw td:last-child {color:#14532d;background:#dcfce7;font-weight:700}</style>'
        f'<script type="application/json">{payload}</script></section>'
        '<script>' + Path(__file__).with_suffix('.js').read_text(encoding='utf-8') + '</script>'
    )
