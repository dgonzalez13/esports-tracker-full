from datetime import datetime, timezone
import unittest

from web_tracker.bet_candidates import candidate, six_rating, first_victory_horizon, six_recent_exception, remaining_first_win_text
from web_tracker.generate_site import render_bet_candidates
from tests.test_underdog_matchups import UnderdogMatchupTests
from tests.test_six_match_stats import SixMatchTests
from six_match_stats import calculate_six_match_stats
from six_match_stats import complete_series_positions


class CandidateTests(unittest.TestCase):
    def test_first_win_positions_count_each_complete_series_once(self):
        rival = self.rival()
        rival['pair_stats']['complete_series_positions'] = complete_series_positions(
            ['VVVVVV', 'EVDDDV', 'DDDDDV', 'EDEDED', 'DDDV'])
        line = candidate(rival, 6)[1]
        self.assertIn('Primera V por partido en series completas de 6 (n=4): '
                      '1: 25.00% | 2: 25.00% | 3: 0.00% | 4: 0.00% | 5: 0.00% | '
                      '6: 25.00% | Ninguna V: 25.00%', line)

    def test_remaining_win_uses_current_prefix_and_separate_sample(self):
        rival = self.rival()
        rival['current_pair_sequence'] = 'DED'
        rival['pair_stats']['next_win_rows'] = [dict(initial_without_win=3, sample=8, win_pct=25)]
        rival['pair_stats']['pair_horizons'].extend([
            dict(initial_without_win=0, horizon=6, sample=20, win_pct=100),
            dict(initial_without_win=3, horizon=6, sample=3, win_pct=200/3),
        ])
        for horizon in (4, 5, 6):
            if horizon == 5:
                for row in rival['pair_stats']['pair_horizons']:
                    if row['horizon'] == 4:
                        row['win_pct'] = 80
            line = candidate(rival, horizon)[1]
            self.assertIn('Proximo partido: 25.00% (n=8)', line)
            self.assertIn('Hasta partido 6: 66.67% (n=3)', line)
            self.assertNotIn('V del ', line)

    def test_remaining_win_distinguishes_no_sample_from_zero_percent(self):
        rival = self.rival()
        rival['current_pair_sequence'] = 'DDD'
        self.assertIn('sin muestra (n=0)', remaining_first_win_text(rival))
        rival['pair_stats']['pair_horizons'].append(
            dict(initial_without_win=3, horizon=6, sample=2, win_pct=0))
        self.assertIn('0.00% (n=2)', remaining_first_win_text(rival))
        rival['pair_cancelled'] = 1
        self.assertIn('sin dato comparable por cancelaciones', remaining_first_win_text(rival))

    def rival(self):
        return dict(historical_played=100, historical_wins=50, historical_losses=20,
                    historical_win_pct=50, wins=0, sequence='', current_pair_sequence='',
                    last20={'available': 20, 'gap': 30, 'win_pct': 50},
                    pair_stats={'complete_series': 20, 'zero_win_series': 0,
                                'pair_horizons': [dict(league='GT', horizon=h, initial_without_win=k,
                                                       sample=10, win_pct=95)
                                                  for h in (4, 5) for k in range(h)]},
                    pair_fixtures=[{'timestamp': f'2026-10-31T{10+i:02}:00:00+00:00', 'started': False}
                                   for i in range(6)])

    def test_eadriatic_candidates_without_calendar_keep_statistics_and_filters(self):
        for horizon in (4, 5, 6):
            data, rival = UnderdogMatchupTests().data()
            data['leagues']['EADRIATIC'] = data['leagues'].pop('GT')
            rival.update(self.rival())
            rival['pair_fixtures'] = []
            for row in rival['pair_stats']['pair_horizons']:
                if row['horizon'] < horizon:
                    row['win_pct'] = 80
            result = candidate(rival, horizon, league='EADRIATIC')
            self.assertEqual(result[0], '9999')
            self.assertIn('Sin calendario', result[1])
            self.assertNotIn('11:00', result[1])
            self.assertIn('EADRIATIC David - Fox', render_bet_candidates(data))
            self.assertIsNone(candidate(rival, horizon, league='GT'))
            rival['current_pair_sequence'] = 'V'
            self.assertIsNone(candidate(rival, horizon, league='EADRIATIC'))

    def test_calendarless_eadriatic_keeps_samples_and_exclusions(self):
        data, rival = UnderdogMatchupTests().data()
        data['leagues']['EADRIATIC'] = data['leagues'].pop('GT')
        rival.update(self.rival())
        rival['pair_fixtures'] = []
        for row in rival['pair_stats']['pair_horizons']:
            row['sample'] = 9
        rival['pair_stats']['complete_series'] = 7
        self.assertNotIn('EADRIATIC David - Fox', render_bet_candidates(data))
        rival['pair_stats']['complete_series'] = 8
        self.assertIn('EADRIATIC David - Fox', render_bet_candidates(data))
        data['h2h_exclusions'] = [('EADRIATIC', 'david', 'fox')]
        self.assertNotIn('EADRIATIC David - Fox', render_bet_candidates(data))

    def test_number_and_stake_for_both_progressions(self):
        for horizon, initial in [(4, 10), (5, 5), (6, 3)]:
            for played in range(horizon):
                rival = self.rival()
                rival['current_pair_sequence'] = 'D' * played
                if horizon == 5:
                    for row in rival['pair_stats']['pair_horizons']:
                        if row['horizon'] == 4:
                            row['win_pct'] = 80
                line = candidate(rival, horizon)[1]
                self.assertTrue(line.startswith(f'[{played+1}] {initial * 2**played} 11:00'))
                self.assertEqual(line.count(' --- '), horizon-played-1)

    def test_strict_filters_results_missing_data_and_horizon(self):
        for updates in [dict(historical_wins=34),
                        dict(last20={'available': 20, 'win_pct': 34}),
                        dict(current_pair_sequence='DV'), dict(current_pair_sequence='DDDD'),
                        dict(pair_fixtures=[])]:
            rival = self.rival()
            rival.update(updates)
            self.assertIsNone(candidate(rival, 4), updates)
        rival = self.rival()
        rival['pair_fixtures'][0]['started'] = True
        self.assertIn('pendiente de resultado', candidate(rival, 4)[1])

    def test_missing_last20_excludes_four_and_five(self):
        rival = self.rival()
        for recent in ({}, {'available': 12}):
            rival['last20'] = recent
            self.assertIsNone(candidate(rival, 4))
            self.assertIsNone(candidate(rival, 5))

    def test_missing_hours_not_invented(self):
        rival = self.rival()
        rival['pair_fixtures'] = rival['pair_fixtures'][:1]
        self.assertIn('Faltan 5 horarios', candidate(rival, 6)[1])

    def test_six_recent_improvement_requires_twenty_and_strict_positive_gap(self):
        for available, gap, accepted in [(19, 30, False), (20, None, False),
                                        (20, -5, False), (20, 0, False), (20, 5, True)]:
            rival = self.rival()
            rival.update(historical_wins=31, historical_losses=50,
                         last20={'available': available, 'gap': gap, 'win_pct': 50})
            self.assertEqual(candidate(rival, 6) is not None, accepted)
            self.assertEqual(six_recent_exception(rival), accepted)
            if accepted:
                self.assertEqual(six_rating(rival)[0], 4)
            else:
                self.assertIsNone(six_rating(rival))

    def test_six_exception_keeps_all_other_filters(self):
        for updates in [dict(historical_wins=30), dict(current_pair_sequence='V'),
                        dict(current_pair_sequence='DDDDDD'), dict(pair_fixtures=[]),
                        dict(pair_stats={'complete_series': 7, 'zero_win_series': 0}),
                        dict(pair_stats={'complete_series': 19, 'zero_win_series': 1})]:
            rival = self.rival()
            rival.update(historical_wins=31, historical_losses=50,
                         last20={'available': 20, 'gap': 5, 'win_pct': 45})
            rival.update(updates)
            self.assertIsNone(candidate(rival, 6), updates)

    def test_recent_exception_label_and_values_are_visible_only_in_six(self):
        data, rival = UnderdogMatchupTests().data()
        rival.update(self.rival())
        rival.update(historical_wins=31, historical_losses=50,
                     last20={'available': 20, 'gap': 5, 'win_pct': 45})
        html = render_bet_candidates(data)
        self.assertIn('candidate-level-4', html)
        self.assertIn('Excepci\u00f3n por mejora en \u00faltimos 20', html)
        self.assertIn('Dif. historica: -19.00 pp; Dif.20: +5.00 pp', html)
        self.assertEqual(html.count('GT David - Fox'), 1)
        self.assertIsNone(candidate(rival, 4))
        self.assertIsNone(candidate(rival, 5))
        rival['historical_losses'] = 41
        self.assertFalse(six_recent_exception(rival))
        self.assertEqual(six_rating(rival)[0], 3)

    def test_six_levels_and_independent_filters(self):
        for wins, losses, level in [(31, 20, 1), (31, 31, 2), (31, 36, 2),
                                     (31, 37, 3), (31, 41, 3), (31, 42, None), (30, 31, None)]:
            rival = self.rival()
            rival.update(historical_wins=wins, historical_losses=losses, last20={})
            rating = six_rating(rival)
            self.assertEqual(rating[0] if rating else None, level)
            self.assertEqual(candidate(rival, 6) is not None, level is not None)
            self.assertIsNone(candidate(rival, 4))

    def test_new_average_individual_and_horizon_boundaries(self):
        for pct, pct20, four, five, expected in [(35, 45, 90, 95, 4), (45, 35, 90, 95, 4),
                (35, 44, 95, 95, None), (34.99, 60, 95, 95, None), (60, 34.99, 95, 95, None),
                (40, 40, 89.99, 90, 5), (40, 40, 89, 89.99, None), (40, 40, None, 95, 5)]:
            rival = self.rival()
            rival['historical_wins'] = pct
            rival['last20']['win_pct'] = pct20
            for row in rival['pair_stats']['pair_horizons']:
                row['win_pct'] = four if row['horizon'] == 4 else five
                row['sample'] = 0 if row['win_pct'] is None else 10
            self.assertEqual(first_victory_horizon(rival), expected, (pct,pct20,four,five))
            self.assertEqual(candidate(rival, 4) is not None, expected == 4)
            self.assertEqual(candidate(rival, 5) is not None, expected == 5)

    def test_short_candidates_use_one_six_match_progression(self):
        data, rival = UnderdogMatchupTests().data()
        rival.update(self.rival())
        rival['pair_stats']['complete_series'] = 0
        for short in (4, 5):
            for row in rival['pair_stats']['pair_horizons']:
                row['win_pct'] = 80 if row['horizon'] < short else 95
            for played in (0, 5):
                rival['current_pair_sequence'] = 'D' * played
                html = render_bet_candidates(data)
                self.assertIn('Candidatos a 6 partidos', html)
                self.assertEqual(html.count('class="candidate-horizon"'), 1)
                self.assertEqual(html.count('GT David - Fox'), 1)
                self.assertIn(f'GT David - Fox [{played + 1}] {3 * 2**played} ', html)
                self.assertIn('Sin V en series completas de 6: sin muestra', html)

    def test_small_samples_move_directly_to_six(self):
        for horizon in (4, 5):
            for sample in (1, 9, 10):
                data, rival = UnderdogMatchupTests().data()
                rival.update(self.rival())
                rival['pair_stats']['complete_series'] = 8
                rival['pair_stats']['zero_win_series'] = 0
                for row in rival['pair_stats']['pair_horizons']:
                    if horizon == 5 and row['horizon'] == 4:
                        row['win_pct'] = 80
                    if row['horizon'] == horizon:
                        row['sample'] = sample
                self.assertEqual(candidate(rival, horizon) is not None, sample >= 10)
                self.assertIsNone(candidate(rival, 5 if horizon == 4 else 4))
                self.assertEqual(candidate(rival, 6) is not None, True)
                html = render_bet_candidates(data)
                self.assertEqual(html.count('GT David - Fox'), 1)
                section = html.split('Candidatos a 6 partidos')[1]
                self.assertIn('GT David - Fox', section)
                self.assertNotIn('Nivel None', html)
                self.assertIn('GT David - Fox [1] 3 ', section)

    def test_transferred_candidates_require_eight_complete_series(self):
        for horizon in (4, 5):
            for complete_series in (0, 6, 7, 8, 9):
                data, rival = UnderdogMatchupTests().data()
                rival.update(self.rival())
                rival['pair_stats']['complete_series'] = complete_series
                for row in rival['pair_stats']['pair_horizons']:
                    row['sample'] = 9
                    if horizon == 5 and row['horizon'] == 4:
                        row['win_pct'] = 80
                self.assertIsNone(candidate(rival, 4))
                self.assertIsNone(candidate(rival, 5))
                self.assertEqual(candidate(rival, 6) is not None, complete_series >= 8)
                self.assertEqual('GT David - Fox' in render_bet_candidates(data), complete_series >= 8)

    def test_six_sample_and_failure_boundaries(self):
        for sample, failures, accepted, warnings in [(7, 0, False, 0), (8, 0, True, 1),
                (9, 0, True, 1), (10, 0, True, 0), (20, 1, True, 1),
                (10, 1, False, 0), (9, 1, False, 0), (8, 1, False, 0), (100, 11, False, 0), (100, 5, True, 1), (100, 6, False, 0)]:
            rival = self.rival()
            rival['pair_stats'] = {'complete_series': sample, 'zero_win_series': failures}
            rating = six_rating(rival)
            self.assertEqual(rating is not None, accepted, (sample, failures))
            if rating:
                self.assertEqual(len(rating[1]), warnings)

    def test_six_limit_applies_to_transfers_and_statistics_end_line(self):
        for sample, failures, accepted in [(8, 0, True), (20, 1, True),
                                            (19, 1, False), (100, 6, False)]:
            data, rival = UnderdogMatchupTests().data()
            rival.update(self.rival())
            rival['pair_stats'].update(complete_series=sample, zero_win_series=failures)
            for short_sample in (9, 10):
                for row in rival['pair_stats']['pair_horizons']:
                    row['sample'] = short_sample
                result = candidate(rival, 6, include_short_horizons=True)
                self.assertEqual(result is not None, accepted)
                html = render_bet_candidates(data)
                self.assertEqual('GT David - Fox' in html, accepted)
                if accepted:
                    suffix = f'[n={sample}; Sin V={failures * 100 / sample:.2f}%]'
                    self.assertTrue(result[1].endswith(suffix))
                    self.assertIn(suffix + '</span>', html)

    def test_six_color_label_and_warning_rendered(self):
        data, rival = UnderdogMatchupTests().data()
        rival.update(self.rival())
        rival.update(historical_wins=31, historical_losses=39, last20={},
                     pair_stats={'complete_series': 9, 'zero_win_series': 0})
        html = render_bet_candidates(data)
        self.assertIn('candidate-level-3', html)
        self.assertIn('Nivel 3', html)
        self.assertIn('Solo 9 series de 6', html)
        self.assertEqual(html.count('GT David - Fox'), 1)

    def test_source_exclusions_and_duplicate_groups(self):
        data, rival = UnderdogMatchupTests().data()
        rival.update(self.rival())
        data['leagues']['GT']['groups'] *= 2
        html = render_bet_candidates(data)
        self.assertEqual(html.count('GT David - Fox'), 1)
        data['h2h_exclusions'] = [('GT', 'david', 'fox')]
        self.assertNotIn('GT David - Fox', render_bet_candidates(data))

    def test_long_sessions_contribute_first_six_without_sliding_samples(self):
        records = SixMatchTests().history(sequence='DDDDDVDD')[-8:]
        payload = calculate_six_match_stats(records, datetime(2026, 9, 3, tzinfo=timezone.utc),
                                            pair=('GT', 'david', 'fox'))
        rows = [r for r in payload['pair_horizons'] if r['initial_without_win'] == 0]
        self.assertEqual([r['sample'] for r in rows], [1, 1, 1])
        self.assertEqual([r['win_pct'] for r in rows], [0, 0, 100])
        self.assertEqual(payload['complete_series'], 0)


if __name__ == '__main__':
    unittest.main()
