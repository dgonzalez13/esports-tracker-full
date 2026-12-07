"""Candidate formatting; no bets are placed by this module."""
from datetime import datetime
from zoneinfo import ZoneInfo


def six_sample_allowed(rival):
    stats = rival.get('pair_stats', {})
    sample = stats.get('complete_series', 0)
    failures = stats.get('zero_win_series')
    return (sample >= 8 and failures is not None and 0 <= failures <= sample
            and failures * 100 <= 5 * sample)


def six_recent_exception(rival):
    total = rival.get('historical_played', 0)
    recent = rival.get('last20', {})
    return bool(total and (rival.get('historical_wins', 0)-rival.get('historical_losses', 0))*100 < -10*total
                and recent.get('available') == 20 and recent.get('gap') is not None
                and recent['gap'] > 0)


def six_rating(rival):
    total = rival.get('historical_played', 0)
    wins = rival.get('historical_wins', 0)
    losses = rival.get('historical_losses', 0)
    stats = rival.get('pair_stats', {})
    sample = stats.get('complete_series', 0)
    failures = stats.get('zero_win_series')
    recent_exception = six_recent_exception(rival)
    if (not total or wins * 100 <= 30 * total
            or ((wins-losses)*100 < -10*total and not recent_exception)
            or not six_sample_allowed(rival)):
        return None
    level = 4 if recent_exception else 1 if wins > losses else 2 if (wins-losses)*100 >= -5*total else 3
    warnings = []
    if recent_exception:
        warnings.append(f'Dif. historica: {(wins-losses)*100/total:+.2f} pp; Dif.20: {rival["last20"]["gap"]:+.2f} pp (20 partidos)')
    if sample in (8, 9):
        warnings.append(f'Solo {sample} series de 6')
    if failures * 100 >= 5 * sample:
        warnings.append(f'Sin V: {failures * 100 / sample:.2f}%')
    return level, warnings


def first_victory_horizon(rival, played=None):
    total = rival.get('historical_played', 0)
    recent = rival.get('last20', {})
    if not total or recent.get('available') != 20 or recent.get('win_pct') is None:
        return None
    pct = rival.get('historical_wins', 0)*100/total
    pct20 = recent['win_pct']
    if pct < 35 or pct20 < 35 or (pct+pct20)/2 < 40:
        return None
    if played is None:
        played = len(rival.get('current_pair_sequence', rival.get('sequence', '')))
    rows = rival.get('pair_stats', {}).get('pair_horizons', [])
    def probability(horizon):
        row = next((r for r in rows if r['initial_without_win'] == played and r['horizon'] == horizon), None)
        return row.get('win_pct') if row and row.get('sample', 0) > 0 and played < horizon else None
    four = probability(4)
    if four is not None and four >= 90:
        return 4
    five = probability(5)
    return 5 if five is not None and five >= 90 else None


def first_victory_sample(rival, horizon, played=None):
    if played is None:
        played = len(rival.get('current_pair_sequence', rival.get('sequence', '')))
    return next((row for row in rival.get('pair_stats', {}).get('pair_horizons', [])
                 if row['initial_without_win'] == played and row['horizon'] == horizon), {})


def missing_schedule_text(rival):
    message = 'Sin calendario: comprobar horarios y resultados manualmente'
    inferred = rival.get('inferred_pair')
    if inferred:
        message += (f' [Registrados: {inferred["observed"]}; '
                    f'posibles pendientes hasta 6: {inferred["possible_remaining"]}]')
    return message


def candidate_fixtures(rival, league, remaining):
    official = rival.get('pair_fixtures', [])
    if official:
        return official[:remaining]
    inferred = rival.get('inferred_pair', {}) if league == 'EADRIATIC' else {}
    return inferred.get('estimated_fixtures', [])[:remaining]


def remaining_first_win_text(rival):
    """Use the historical no-win prefix matching the current series, not all series."""
    played = len(rival.get('current_pair_sequence', rival.get('sequence', '')))
    next_row = next((row for row in rival.get('pair_stats', {}).get('next_win_rows', [])
                     if row['initial_without_win'] == played), {})
    def probability(row):
        if not row.get('sample') or row.get('win_pct') is None:
            return 'sin muestra (n=0)'
        return f'{row["win_pct"]:.2f}% (n={row["sample"]})'
    label = f'[Proximo partido: {probability(next_row)}]'
    if rival.get('pair_cancelled'):
        return label + ' [Hasta partido 6: sin dato comparable por cancelaciones]'
    row = first_victory_sample(rival, 6)
    return label + f' [Hasta partido 6: {probability(row)}]'


def position_frequencies_text(rival, outcome, first_win=None):
    stats = rival.get('pair_stats', {}).get('complete_series_positions', {})
    label = {'first_wins': 'Primera V por partido', 'second_wins': 'Segunda V por partido',
             'first_draws': 'Primer E por partido'}[outcome]
    if first_win is not None:
        stats = stats.get('after_first_win', {}).get(first_win, {})
        label += f' tras V1 en el {first_win}'
    sample = stats.get('sample', 0)
    if not sample:
        return f' [{label} en series completas de 6: sin muestra (n=0)]'
    rates = ' | '.join(f'{position}: {count / sample:.2%}' for position, count in
                       enumerate(stats[outcome], start=(first_win or 0) + 1))
    if outcome == 'first_wins':
        rates += f' | Ninguna V: {stats["without_win"] / sample:.2%}'
    elif outcome == 'first_draws':
        rates += f' | Ningún E: {stats["without_draw"] / sample:.2%}'
    elif outcome == 'second_wins':
        rates += f' | Sin segunda V: {stats["without_second_win"] / sample:.2%}'
    return f' [{label} en series completas de 6 (n={sample}): {rates}]'


def draw_candidate(rival, league):
    """Six-match deadline with >80% conditional first-draw history."""
    sequence = rival.get('current_pair_sequence', rival.get('sequence', ''))
    stats = rival.get('pair_stats', {})
    total, draws = stats.get('complete_series', 0), stats.get('draw_series', 0)
    if 'E' in sequence or not total or not 0 <= draws <= total or draws * 100 <= total * 80:
        return None
    effective_total = max(0, 6 - rival.get('pair_cancelled', 0))
    for horizon in (6,):
        if not len(sequence) < horizon <= effective_total:
            continue
        row = next((r for r in stats.get('draw_horizons', [])
                    if r['initial_without_draw'] == len(sequence) and r['horizon'] == horizon), {})
        if not row.get('sample') or row.get('draw_pct') is None or row['draw_pct'] <= 80:
            continue
        remaining = horizon - len(sequence)
        fixtures = candidate_fixtures(rival, league, remaining)
        if not fixtures and (league != 'EADRIATIC' or not rival.get('calendarless_allowed', True)):
            return None
        hours = [datetime.fromisoformat(f['timestamp']).astimezone(ZoneInfo('Europe/Madrid'))
                 .strftime('%H:%M') for f in fixtures]
        line = f'[{len(sequence) + 1}] ' + (' --- '.join(hours) if hours else missing_schedule_text(rival))
        if fixtures and fixtures[0].get('estimated'):
            line += ' [Horario estimado; validar manualmente]'
        if fixtures and fixtures[0].get('started'):
            line += ' [Iniciado: pendiente de resultado; numero provisional]'
        if fixtures and len(fixtures) < remaining:
            line += f' [Faltan {remaining - len(fixtures)} horarios por publicar]'
        if rival.get('pair_cancelled'):
            line += f' [{rival["pair_cancelled"]} cancelado(s); maximo {effective_total} partidos efectivos]'
        if row['sample'] < 10:
            line += ' [Muestra pequena]'
        line += (f' [E del {len(sequence) + 1} al {horizon} | sin E en los {len(sequence)} previos: '
                 f'{row["draw_pct"]:.2f}% (n={row["sample"]})]')
        line += position_frequencies_text(rival, 'first_draws')
        line += f' [Al menos un E en 6: {draws / total:.2%} (n={total})]'
        return horizon, fixtures[0]['timestamp'] if fixtures else '9999', line, row['sample']
    return None


def candidate(rival, horizon, league=None, *, include_short_horizons=False):
    sequence = rival.get('current_pair_sequence', rival.get('sequence', ''))
    effective_total = max(0, 6 - rival.get('pair_cancelled', 0))
    target = min(horizon, effective_total)
    if 'V' in sequence or len(sequence) >= target:
        return None
    original_horizon = first_victory_horizon(rival)
    small_sample = (original_horizon is not None
                    and first_victory_sample(rival, original_horizon).get('sample', 0) < 10)
    if horizon == 6:
        stats = rival.get('pair_stats', {})
        sample = stats.get('complete_series', 0)
        failures = stats.get('zero_win_series')
        if sample and failures is not None and failures * 100 > 5 * sample:
            return None
        short_qualified = False
        if include_short_horizons:
            for played in range(len(sequence), -1, -1):
                short = first_victory_horizon(rival, played)
                if short and first_victory_sample(rival, short, played).get('sample', 0) >= 10:
                    short_qualified = True
                    break
        if not (short_qualified or six_rating(rival) or (small_sample and six_sample_allowed(rival))):
            return None
    elif horizon in (4, 5) and (original_horizon != horizon or small_sample):
        return None
    fixtures = candidate_fixtures(rival, league, target - len(sequence))
    if not fixtures and (league != "EADRIATIC" or not rival.get("calendarless_allowed", True)):
        return None
    number = len(sequence) + 1
    stake = {4: 10, 5: 5, 6: 3}[horizon] * 2 ** (number - 1)
    hours = [datetime.fromisoformat(f['timestamp']).astimezone(ZoneInfo('Europe/Madrid'))
             .strftime('%H:%M') for f in fixtures]
    schedule_text = ' --- '.join(hours) if fixtures else missing_schedule_text(rival)
    line = f'[{number}] {stake} ' + schedule_text
    if fixtures and fixtures[0].get('estimated'):
        line += ' [Horario estimado; validar manualmente]'
    if horizon in (4, 5):
        row = first_victory_sample(rival, horizon)
        line += f' [{row["win_pct"]:.2f}% (n={row["sample"]})]'
    if rival.get('pair_cancelled'):
        line += f' [{rival["pair_cancelled"]} cancelado(s); máximo {effective_total} partidos efectivos]'
    if fixtures and fixtures[0].get('estimated') and fixtures[0].get('started'):
        line += ' [Hora estimada pasada: falta resultado, no se avanza el paso]'
    elif fixtures and fixtures[0].get('started'):
        line += ' [Iniciado: pendiente de resultado; número provisional]'
    missing = target - len(sequence) - len(fixtures)
    if missing and fixtures:
        line += f' --- Faltan {missing} horarios por publicar'
    line += ' ' + remaining_first_win_text(rival)
    if horizon == 6:
        line += position_frequencies_text(rival, 'first_wins')
        if sample and failures is not None and 0 <= failures <= sample:
            line += f' [n={sample}; Sin V={failures * 100 / sample:.2f}%]'
        else:
            line += ' [Sin V en series completas de 6: sin muestra]'
    return fixtures[0]['timestamp'] if fixtures else '9999', line


def repeat_candidate(rival, league, minimum_prior=20, initial_stake=20):
    """Up to three remaining games, using the percentages in Repeat Victory."""
    sequence = rival.get('sequence', '')
    played = len(sequence)
    if not 3 <= played < 6 or sequence.count('V') != 1 or sequence.index('V') not in (0, 1):
        return None
    prior = rival.get('historical_played', 0) - played
    wins = rival.get('historical_wins', 0) - 1
    recent = rival.get('prior20', {})
    if prior < minimum_prior or wins < 0 or recent.get('available') != 20 or recent.get('win_pct') is None:
        return None
    pct, pct20 = wins*100/prior, recent['win_pct']
    if pct < 30 or (pct+pct20)/2 <= 40:
        return None
    position = sequence.index('V') + 1
    sample = next((r for r in rival.get('pair_stats', {}).get('pair_repeat_rows', [])
                   if r['league'] == league and r['win_position'] == position and r['played'] == played), None)
    pct6 = sample.get('repeat_by_6_pct') if sample else None
    if (pct6 is None or pct6 < 85
            or sample.get('repeat_by_6_sample', sample.get('sample', 0)) <= 0):
        return None
    total = max(0, 6-rival.get('pair_cancelled', 0))
    remaining = max(0, total-played)
    fixtures = rival.get('pair_fixtures', [])[:remaining]
    if not fixtures:
        return None
    stars = int(pct < 40 or pct20 < 40) + int(85 <= pct6 <= 90)
    hours = [datetime.fromisoformat(f['timestamp']).astimezone(ZoneInfo('Europe/Madrid'))
             .strftime('%H:%M') for f in fixtures]
    stake = initial_stake * 2 ** (played-3)
    line = f'[{played+1}] {stake} ' + ' --- '.join(hours)
    if fixtures[0].get('started'):
        line += ' [Iniciado: pendiente de resultado; número provisional]'
    if rival.get('pair_cancelled'):
        line += f' [Solo {remaining} partidos efectivos pendientes por cancelación]'
    if len(fixtures) < remaining:
        line += f' [Faltan {remaining-len(fixtures)} horarios por publicar]'
    return fixtures[0]['timestamp'], '*'*stars, line + position_frequencies_text(rival, 'second_wins', position)


def first_win_window_candidate(rival, league, minimum_sample=10):
    sequence = rival.get('current_pair_sequence', rival.get('sequence', ''))
    if sequence.count('V') != 1:
        return None
    first, played = sequence.index('V')+1, len(sequence)
    rows = rival.get('pair_stats', {}).get('first_win_followups', [])
    if sequence.endswith('V'):
        consecutive = next((r for r in rows if r['league'] == league
                            and r['first_win_position'] == first and r['window'] == 1), None)
        if (not consecutive or not consecutive.get('sample') or consecutive.get('win_pct') is None
                or consecutive['win_pct'] <= 50):
            return None
    effective_total = max(0, 6-rival.get('pair_cancelled', 0))
    targets = []
    for row in rows:
        if (row['league'] != league or row['first_win_position'] != first
                or row.get('win_pct') is None or row['win_pct'] <= 90 or not row.get('sample')):
            continue
        window = row['window']
        if window not in (1, 3, 4, 5, 0) or (window == 0 and first not in (4, 5)):
            continue
        deadline = 6 if window == 0 else first+window
        if played < deadline <= min(6, effective_total) and deadline-played <= 5:
            targets.append((deadline, row))
    if not targets:
        return None
    deadline, row = min(targets, key=lambda item: item[0])
    if row['sample'] < minimum_sample:
        return None
    remaining = deadline-played
    schedule_remaining = effective_total-played
    fixtures = candidate_fixtures(rival, league, schedule_remaining)
    if not fixtures and (league != "EADRIATIC" or not rival.get("calendarless_allowed", True)):
        return None
    stake = 80 // 2**(remaining-1)
    hours = [datetime.fromisoformat(f['timestamp']).astimezone(ZoneInfo('Europe/Madrid'))
             .strftime('%H:%M') for f in fixtures]
    schedule_text = ' --- '.join(hours) if fixtures else missing_schedule_text(rival)
    line = f'[{played+1}] {stake} ' + schedule_text
    if fixtures and fixtures[0].get('estimated'):
        line += ' [Horario estimado; validar manualmente]'
    line += f' [Hasta partido {deadline}: {row["win_pct"]:.2f}% (n={row["sample"]})]'
    if deadline != 6:
        sixth_window = 6-first if first <= 3 else 0
        sixth = next((r for r in rows if r['league'] == league
                      and r['first_win_position'] == first and r['window'] == sixth_window), {})
        if sixth.get('sample') and sixth.get('win_pct') is not None:
            line += f' [Hasta partido 6: {sixth["win_pct"]:.2f}% (n={sixth["sample"]})]'
        else:
            line += ' [Hasta partido 6: sin muestra (n=0)]'
    if rival.get('pair_cancelled'):
        line += (f' [{rival["pair_cancelled"]} cancelado(s); maximo {effective_total} partidos efectivos; '
                 'porcentaje hasta 6 como referencia historica]')
    if fixtures and fixtures[0].get('estimated') and fixtures[0].get('started'):
        line += ' [Hora estimada pasada: falta resultado, no se avanza el paso]'
    elif fixtures and fixtures[0].get('started'):
        line += ' [Iniciado: pendiente de resultado; número provisional]'
    if fixtures and len(fixtures) < schedule_remaining:
        line += f' [Faltan {schedule_remaining-len(fixtures)} horarios por publicar hasta partido {effective_total}]'
    line += position_frequencies_text(rival, 'second_wins', first)
    return fixtures[0]['timestamp'] if fixtures else '9999', line
