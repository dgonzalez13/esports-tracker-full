"""Leakage-free empirical frequencies for inferred six-match sessions."""
from collections import defaultdict
from datetime import timedelta

from current_streaks_v2 import _record_time, split_player_sessions

GAP_LABELS = ("A por detrás (< −5 pp)", "Equilibrados (−5 a +5 pp)",
              "Ventaja de A (>5 a 15 pp)", "Ventaja amplia de A (>15 pp)")
REPEAT_BANDS = (">40%", "35–40% (incluidos)", "30–<35%")
REPEAT_CONDITIONS = ("Victoria en el primer partido", "Victoria en el segundo partido",
                     "Primera victoria en el segundo partido")


def gap_band(wins, losses, played):
    # Compare counts before dividing, avoiding floating-point boundary drift.
    difference = (wins - losses) * 100
    return 0 if difference < -5 * played else 1 if difference <= 5 * played else 2 if difference <= 15 * played else 3


def horizon_observed(sequence, start, horizon):
    """A win settles the event early; no-win needs observation to the deadline."""
    return start < horizon and (len(sequence) >= horizon or 'V' in sequence[start:horizon])


def failure_series_metrics(failures):
    """Intervals count complete series, including the next failure (adjacent = 1)."""
    failures = list(failures)
    positions = [i for i, failed in enumerate(failures) if failed]
    intervals = [b-a for a, b in zip(positions, positions[1:])]
    return {
        'series_since_failure': len(failures)-1-positions[-1] if positions else None,
        'failure_interval_mean': sum(intervals)/len(intervals) if intervals else None,
        'failure_interval_count': len(intervals),
    }


def pair_repeat_statistics(sequences):
    """Ordered same-pair observations; no prior percentage or gap buckets."""
    counts = defaultdict(lambda: [0] * 8)
    for league, sequence in sequences:
        sequence = sequence[:6]
        for played in range(1, min(6, len(sequence))):
            prefix = sequence[:played]
            if prefix.count('V') != 1 or prefix.index('V') not in (0, 1):
                continue
            sample = counts[(league, prefix.index('V')+1, played)]
            sample[0] += 1
            sample[1] += sequence[played] == 'V'
            for index, horizon in enumerate((4, 5, 6), 1):
                if horizon_observed(sequence, played, horizon):
                    sample[index*2] += 1
                    sample[index*2+1] += 'V' in sequence[played:horizon]
    result = []
    for (league, position, played), sample in sorted(counts.items()):
        row = dict(league=league, win_position=position, played=played,
                   sample=sample[0], next_win_sample=sample[0], next_win_pct=sample[1]*100/sample[0])
        for index, horizon in enumerate((4, 5, 6), 1):
            row[f'repeat_by_{horizon}_sample'] = sample[index*2]
            row[f'repeat_by_{horizon}_pct'] = sample[index*2+1]*100/sample[index*2] if sample[index*2] else None
        result.append(row)
    return result


def first_win_next_statistics(sequences):
    """Win in the next single match, conditional on no earlier win in the series."""
    counts = defaultdict(lambda: [0, 0])
    for league, sequence in sequences:
        for k, result in enumerate(sequence[:6]):
            if 'V' in sequence[:k]:
                break
            sample = counts[(league, k)]
            sample[0] += 1
            sample[1] += result == 'V'
    return [dict(league=league, initial_without_win=k, sample=sample,
                 win_pct=wins * 100 / sample if sample else None)
            for (league, k), (sample, wins) in sorted(counts.items())]


def complete_series_positions(sequences):
    complete = [seq for seq in sequences if len(seq) == 6 and set(seq) <= {'V', 'E', 'D'}]
    after_first_win = {}
    for first in range(1, 6):
        group = [seq for seq in complete if seq.find('V') == first - 1]
        second_positions = [seq.find('V', first) for seq in group]
        after_first_win[first] = {
            'sample': len(group),
            'second_wins': [second_positions.count(i) for i in range(first, 6)],
            'without_second_win': second_positions.count(-1),
        }
    return {
        'sample': len(complete),
        'first_wins': [sum(seq.find('V') == i for seq in complete) for i in range(6)],
        'without_win': sum('V' not in seq for seq in complete),
        'first_draws': [sum(seq.find('E') == i for seq in complete) for i in range(6)],
        'without_draw': sum('E' not in seq for seq in complete),
        'after_first_win': after_first_win,
    }


def first_win_followups(sequences):
    """Follow-ups by first-win position, bounded by the sixth encounter."""
    counts = defaultdict(lambda: [0, 0])
    starts = defaultdict(int)
    leagues = set()
    for league, sequence in sequences:
        leagues.add(league)
        sequence = sequence[:6]
        if 'V' not in sequence:
            continue
        start = sequence.index('V') + 1
        starts[(league, start)] += 1
        for window in (1, 3, 4, 5, 0):
            if window == 0:
                if not 3 < start < 6:
                    continue
                horizon = 6
            else:
                horizon = start + window
                if horizon > 6:
                    continue
            if horizon_observed(sequence, start, horizon):
                counts[(league, start, window)][0] += 1
                counts[(league, start, window)][1] += 'V' in sequence[start:horizon]
    return [dict(league=league, first_win_position=position, window=window,
                 first_win_series=starts[(league, position)],
                 sample=sample, win_pct=wins*100/sample if sample else None)
            for league in sorted(leagues) for position in range(1, 7) for window in (1, 3, 4, 5, 0)
            for sample, wins in [counts[(league, position, window)]]]


def calculate_six_match_stats(records, reference_time, minimum_prior=20, pair=None):
    # Keep all opponents when splitting player sessions, even for a single pair.
    players = defaultdict(list)
    seen = set()
    for row in records:
        stamp = _record_time(row)
        if stamp is None or stamp > reference_time or row.get("result") not in {"V", "E", "D"}:
            continue
        if pair is not None and (row.get("league"), row.get("player_key")) != pair[:2]:
            continue
        key = (row.get("league"), row.get("player_key"), row.get("match_id") or stamp,
               row.get("rival_key"))
        if key in seen:
            continue
        seen.add(key)
        players[key[:2]].append(row)
    counts = defaultdict(lambda: [[0, 0] for _ in range(6)])
    horizons = defaultdict(lambda: [0, 0])
    gap_counts = defaultdict(lambda: [[0, 0] for _ in range(6)])
    gap_horizons = defaultdict(lambda: [0, 0])
    win_gap_horizons = defaultdict(lambda: [0, 0])
    conditional_horizons = defaultdict(lambda: [0, 0])
    pair_horizons = defaultdict(lambda: [0, 0])
    draw_horizons = defaultdict(lambda: [0, 0])
    repeat_counts = defaultdict(lambda: [0] * 5)
    # Active counts: eligible prefixes, four successes, four horizon denominators.
    active_repeat = defaultdict(lambda: [0] * 9)
    active_repeat_gap = defaultdict(lambda: [0] * 9)
    complete = 0
    zero_win_series = 0
    draw_series = 0
    complete_events = defaultdict(list)
    repeat_sequences = []
    followup_sequences = []
    for (league, player), history in players.items():
        prior = defaultdict(list)
        for session in split_player_sessions(history):
            pairs = defaultdict(list)
            for row in session:
                pairs[row["rival_key"]].append(row)
            closed = _record_time(session[-1]) + timedelta(minutes=90) < reference_time
            for rival, matches in pairs.items():
                if pair is not None and rival != pair[2]:
                    continue
                earlier = prior[rival]
                # Longer sessions still have an observed first-four/five/six.
                # Count each session once; never manufacture extra sliding series.
                if matches and closed:
                    followup_sequences.append((league, ''.join(r['result'] for r in matches)))
                    sequence = ''.join(r["result"] for r in matches[:6])
                    repeat_sequences.append((league, sequence))
                    for k in range(6):
                        if 'E' not in sequence[:k]:
                            for horizon in (4, 5, 6):
                                if k < horizon and (len(sequence) >= horizon or 'E' in sequence[k:horizon]):
                                    sample = draw_horizons[(league, k, horizon)]
                                    sample[0] += 1
                                    sample[1] += 'E' in sequence[k:horizon]
                    for k in range(6):
                        if 'V' not in sequence[:k]:
                            for horizon in (4, 5, 6):
                                if horizon_observed(sequence, k, horizon):
                                    sample = pair_horizons[(league, k, horizon)]
                                    sample[0] += 1
                                    sample[1] += 'V' in sequence[k:horizon]
                if 1 <= len(matches) <= 6 and closed:
                    complete += len(matches) == 6
                    draw_series += len(matches) == 6 and any(r['result'] == 'E' for r in matches)
                    zero_win_series += len(matches) == 6 and not any(r['result'] == 'V' for r in matches)
                    if len(matches) == 6:
                        complete_events[(league, player, rival)].append(not any(r['result'] == 'V' for r in matches))
                    if len(earlier) >= minimum_prior:
                        wins = sum(r["result"] == "V" for r in earlier)
                        losses = sum(r["result"] == "D" for r in earlier)
                        pct = wins / len(earlier) * 100
                        band = gap_band(wins, losses, len(earlier))
                        sequence = ''.join(r["result"] for r in matches)
                        repeat_band = 0 if pct > 40 else 1 if pct >= 35 else 2 if pct >= 30 else None
                        if repeat_band is not None:
                            for played in range(1, len(sequence)):
                                prefix = sequence[:played]
                                if prefix.count('V') == 1 and prefix.index('V') in (0, 1):
                                    position = prefix.index('V') + 1
                                    sample = active_repeat[(league, repeat_band, position, played)]
                                    sample[0] += 1
                                    sample[5] += 1
                                    sample[1] += sequence[played] == 'V'
                                    for index, horizon in enumerate((4, 5, 6), 2):
                                        if horizon_observed(sequence, played, horizon):
                                            sample[index + 4] += 1
                                            sample[index] += 'V' in sequence[played:horizon]
                                    for threshold in (0, 5, 10):
                                        if (wins - losses) * 100 <= threshold * len(earlier):
                                            continue
                                        sample = active_repeat_gap[(league, repeat_band, threshold, position, played)]
                                        sample[0] += 1
                                        sample[5] += 1
                                        sample[1] += sequence[played] == 'V'
                                        for index, horizon in enumerate((4, 5, 6), 2):
                                            if horizon_observed(sequence, played, horizon):
                                                sample[index + 4] += 1
                                                sample[index] += 'V' in sequence[played:horizon]
                            for condition, position, eligible in (
                                (0, 1, sequence[0] == 'V'),
                                (1, 2, sequence[1:2] == 'V'),
                                (2, 2, sequence[0] != 'V' and sequence[1:2] == 'V'),
                            ):
                                if eligible and len(sequence) == 6:
                                    sample = repeat_counts[(league, repeat_band, condition)]
                                    sample[0] += 1
                                    sample[1] += sequence[position] == 'V'
                                    for index, horizon in enumerate((4, 5, 6), 2):
                                        sample[index] += 'V' in sequence[position:horizon]
                        for threshold in (35, 40):
                            if pct <= threshold:
                                continue
                            for horizon in (4, 5, 6):
                                if not horizon_observed(sequence, 0, horizon):
                                    continue
                                sample = horizons[(league, threshold, horizon)]
                                sample[0] += 1
                                sample[1] += "V" in sequence[:horizon]
                                sample = gap_horizons[(league, threshold, band, horizon)]
                                sample[0] += 1
                                sample[1] += "V" in sequence[:horizon]
                                for gap_threshold in (0, 5, 10):
                                    if (wins - losses) * 100 > gap_threshold * len(earlier):
                                        sample = win_gap_horizons[(league, threshold, gap_threshold, horizon)]
                                        sample[0] += 1
                                        sample[1] += "V" in sequence[:horizon]
                            for k in range(6):
                                if "V" not in sequence[:k]:
                                    for horizon in (4, 5, 6):
                                        if horizon_observed(sequence, k, horizon):
                                            sample = conditional_horizons[(league, threshold, band, k, horizon)]
                                            sample[0] += 1
                                            sample[1] += "V" in sequence[k:horizon]
                                    if len(sequence) != 6:
                                        continue
                                    sample = counts[(league, threshold)][k]
                                    sample[0] += 1
                                    sample[1] += "V" not in sequence
                                    sample = gap_counts[(league, threshold, band)][k]
                                    sample[0] += 1
                                    sample[1] += "V" not in sequence
                prior[rival].extend(matches)
    intervals = failure_series_metrics(next(iter(complete_events.values()), []) if len(complete_events) <= 1 else [])
    return {**intervals, "pair_repeat_rows": pair_repeat_statistics(repeat_sequences),
            "next_win_rows": first_win_next_statistics(repeat_sequences),
            "first_win_followups": first_win_followups(followup_sequences),
            "complete_series_positions": complete_series_positions(seq for _, seq in followup_sequences),
            "minimum_prior": minimum_prior, "complete_series": complete,
            "zero_win_series": zero_win_series,
            "draw_series": draw_series,
            "draw_horizons": [
                {"league": league, "initial_without_draw": k, "horizon": horizon,
                 "sample": sample, "draw_pct": draws / sample * 100 if sample else None}
                for league in sorted({key[0] for key in players})
                for horizon in (4, 5, 6) for k in range(horizon)
                for sample, draws in [draw_horizons[(league, k, horizon)]]
            ],
            "pair_horizons": [
                {"league": league, "initial_without_win": k, "horizon": horizon,
                 "sample": sample, "win_pct": wins / sample * 100 if sample else None}
                for league in sorted({key[0] for key in players})
                for horizon in (4, 5, 6) for k in range(horizon)
                for sample, wins in [pair_horizons[(league, k, horizon)]]
            ],
            "win_gap_horizons": [
                {"league": league, "threshold": threshold, "gap_threshold": gap_threshold,
                 "horizon": horizon, "sample": sample, "with_win": wins,
                 "win_pct": wins / sample * 100 if sample else None,
                 "without_win_pct": (sample - wins) / sample * 100 if sample else None}
                for league in sorted({key[0] for key in players}) for threshold in (35, 40)
                for gap_threshold in (0, 5, 10) for horizon in (4, 5, 6)
                for sample, wins in [win_gap_horizons[(league, threshold, gap_threshold, horizon)]]
            ],
            "active_repeat_gap_rows": [
                {"league": league, "band": REPEAT_BANDS[band], "gap_threshold": threshold,
                 "win_position": position, "played": played, "sample": counts[0],
                 "next_win_sample": counts[5],
                 "next_win_pct": counts[1] / counts[5] * 100 if counts[5] else None,
                 "repeat_by_4_sample": counts[6],
                 "repeat_by_4_pct": counts[2] / counts[6] * 100 if counts[6] else None,
                 "repeat_by_5_sample": counts[7],
                 "repeat_by_5_pct": counts[3] / counts[7] * 100 if counts[7] else None,
                 "repeat_by_6_sample": counts[8],
                 "repeat_by_6_pct": counts[4] / counts[8] * 100 if counts[8] else None}
                for (league, band, threshold, position, played), counts in sorted(active_repeat_gap.items())
            ],
            "active_repeat_rows": [
                {"league": league, "band": label, "win_position": position, "played": played,
                 "sample": counts[0], "next_win_sample": counts[5],
                 "next_win_pct": counts[1] / counts[5] * 100 if counts[5] else None,
                 "repeat_by_4_sample": counts[6],
                 "repeat_by_4_pct": counts[2] / counts[6] * 100 if counts[6] else None,
                 "repeat_by_5_sample": counts[7],
                 "repeat_by_5_pct": counts[3] / counts[7] * 100 if counts[7] else None,
                 "repeat_by_6_sample": counts[8],
                 "repeat_by_6_pct": counts[4] / counts[8] * 100 if counts[8] else None}
                for league in sorted({key[0] for key in players}) for band, label in enumerate(REPEAT_BANDS)
                for position in (1, 2) for played in range(position, 6)
                for counts in [active_repeat[(league, band, position, played)]]
            ],
            "repeat_rows": [
                {"league": league, "band": label, "condition": label_condition,
                 "sample": counts[0], "next_win_pct": counts[1] / counts[0] * 100 if counts[0] else None,
                 "repeat_by_4_pct": counts[2] / counts[0] * 100 if counts[0] else None,
                 "repeat_by_5_pct": counts[3] / counts[0] * 100 if counts[0] else None,
                 "repeat_by_6_pct": counts[4] / counts[0] * 100 if counts[0] else None,
                 "repeat_by_6": counts[4]}
                for league in sorted({key[0] for key in players})
                for band, label in enumerate(REPEAT_BANDS)
                for condition, label_condition in enumerate(REPEAT_CONDITIONS)
                for counts in [repeat_counts[(league, band, condition)]]
            ],
            "conditional_horizons": [
                {"league": league, "threshold": threshold, "band": label,
                 "initial_without_win": k, "horizon": horizon, "sample": sample,
                 "win_pct": wins / sample * 100 if sample else None}
                for league in sorted({key[0] for key in players}) for threshold in (35, 40)
                for band, label in enumerate(GAP_LABELS) for horizon in (4, 5, 6) for k in range(horizon)
                for sample, wins in [conditional_horizons[(league, threshold, band, k, horizon)]]
            ],
            "gap_horizons": [
                {"league": league, "threshold": threshold, "band": label, "horizon": horizon,
                 "sample": sample, "with_win": wins,
                 "win_pct": wins / sample * 100 if sample else None}
                for league in sorted({key[0] for key in players}) for threshold in (35, 40)
                for band, label in enumerate(GAP_LABELS) for horizon in (4, 5, 6)
                for sample, wins in [gap_horizons[(league, threshold, band, horizon)]]
            ],
            "gap_rows": [
                {"league": league, "threshold": threshold, "band": label, "initial_without_win": k,
                 "sample": sample, "zero_wins": zero,
                 "zero_win_pct": zero / sample * 100 if sample else None,
                 "remaining_win_pct": (sample - zero) / sample * 100 if sample else None}
                for league in sorted({key[0] for key in players}) for threshold in (35, 40)
                for band, label in enumerate(GAP_LABELS)
                for k, (sample, zero) in enumerate(gap_counts[(league, threshold, band)])
            ],
            "horizons": [
                {"league": league, "threshold": threshold, "horizon": horizon,
                 "sample": sample, "with_win": wins,
                 "win_pct": wins / sample * 100 if sample else None,
                 "without_win_pct": (sample - wins) / sample * 100 if sample else None}
                for league in sorted({key[0] for key in players})
                for threshold in (35, 40) for horizon in (4, 5, 6)
                for sample, wins in [horizons[(league, threshold, horizon)]]
            ],
            "rows": [
                {"league": league, "threshold": threshold, "initial_without_win": k,
                 "sample": sample, "zero_wins": zero,
                 "zero_win_pct": zero / sample * 100 if sample else None,
                 "remaining_win_pct": (sample - zero) / sample * 100 if sample else None}
                for league in sorted({key[0] for key in players})
                for threshold in (35, 40)
                for k, (sample, zero) in enumerate(counts[(league, threshold)])
            ]}
