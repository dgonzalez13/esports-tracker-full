import unittest

from web_tracker.bet_candidates import first_win_window_candidate
from web_tracker.generate_site import render_first_win_window_candidates


class WindowCandidateTests(unittest.TestCase):
    def test_selected_deadline_keeps_stake_but_displays_sixth_probability_and_all_hours(self):
        rival = self.rival('DV', {1: 60, 3: 91, 4: 88})
        rival['pair_stats']['first_win_followups'][-1]['sample'] = 7
        line = first_win_window_candidate(rival, 'GT')[1]
        self.assertTrue(line.startswith('[3] 20 '))
        self.assertIn('Hasta partido 5: 91.00% (n=20)', line)
        self.assertIn('Hasta partido 6: 88.00% (n=7)', line)
        self.assertEqual(line.count(' --- '), 3)
        self.assertNotIn('15:00', line)  # Only four pending fixtures, not a seventh match.

    def test_sixth_missing_sample_is_explicit_and_never_uses_another_first_win(self):
        rival = self.rival('V', {1: 95, 5: 100})
        rival['pair_stats']['first_win_followups'][-1]['sample'] = 0
        rival['pair_stats']['first_win_followups'].append(dict(
            league='GT', first_win_position=2, window=4, sample=50, win_pct=99))
        line = first_win_window_candidate(rival, 'GT')[1]
        self.assertIn('Hasta partido 2: 95.00%', line)
        self.assertIn('Hasta partido 6: sin muestra (n=0)', line)
        self.assertEqual(line.count(' --- '), 4)

    def test_cancellations_limit_hours_and_mark_sixth_as_historical(self):
        rival = self.rival('V', {1: 95, 5: 98})
        rival['pair_cancelled'] = 1
        line = first_win_window_candidate(rival, 'GT')[1]
        self.assertIn('Hasta partido 6: 98.00% (n=20)', line)
        self.assertIn('maximo 5 partidos efectivos', line)
        self.assertEqual(line.count(' --- '), 3)

    def rival(self, sequence='V', probabilities=None):
        first = sequence.index('V')+1 if 'V' in sequence else 1
        probabilities = probabilities or {1: 60, 3: 0, 4: 0, 5: 95, 0: 0}
        return dict(rival='B', current_pair_sequence=sequence,
                    pair_stats={'first_win_followups': [dict(league='GT', first_win_position=first,
                        window=window, sample=20, win_pct=pct) for window, pct in probabilities.items()]},
                    pair_fixtures=[dict(timestamp=f'2026-11-09T{hour}:00:00+00:00', started=False)
                                   for hour in range(10, 15)])

    def test_eadriatic_repeat_without_calendar_still_requires_known_victory_and_sample(self):
        rival = self.rival('V', {1: 60, 5: 95})
        rival['pair_fixtures'] = []
        for row in rival['pair_stats']['first_win_followups']:
            row['league'] = 'EADRIATIC'
        result = first_win_window_candidate(rival, 'EADRIATIC')
        self.assertEqual(result[0], '9999')
        self.assertIn('Sin calendario', result[1])
        self.assertIn('95.00% (n=20)', result[1])
        data = {'leagues': {'EADRIATIC': {'groups': [{'recent_h2h': {'players': [
            {'player': 'A', 'rivals': [rival]}]}}]}}}
        self.assertIn('EADRIATIC A - B', render_first_win_window_candidates(data))
        rival['pair_stats']['first_win_followups'][1]['sample'] = 4
        self.assertNotIn('EADRIATIC A - B', render_first_win_window_candidates(data))
        rival['current_pair_sequence'] = ''
        self.assertIsNone(first_win_window_candidate(rival, 'EADRIATIC'))

    def test_recovered_calendar_does_not_keep_repeat_candidate_without_fixture(self):
        rival = self.rival()
        for row in rival['pair_stats']['first_win_followups']:
            row['league'] = 'EADRIATIC'
        rival.update(pair_fixtures=[], calendarless_allowed=False)
        self.assertIsNone(first_win_window_candidate(rival, 'EADRIATIC'))
        rival['calendarless_allowed'] = True
        self.assertIsNotNone(first_win_window_candidate(rival, 'EADRIATIC'))

    def test_sample_thresholds_and_optional_rows(self):
        for sample in (0, 4, 5, 9, 10, 11):
            rival = self.rival('V', {1: 60, 5: 95})
            rival['pair_stats']['first_win_followups'][1]['sample'] = sample
            self.assertEqual(first_win_window_candidate(rival, 'GT') is not None, sample >= 10)
            self.assertEqual(first_win_window_candidate(rival, 'GT', minimum_sample=5) is not None, sample >= 5)
            data = {'leagues': {'GT': {'groups': [{'recent_h2h': {'players': [
                {'player': 'A', 'rivals': [rival]}]}}]}}}
            html = render_first_win_window_candidates(data)
            self.assertEqual('GT A - B' in html, sample >= 5)
            self.assertEqual('<span class="repeat-low-sample" hidden>' in html, 5 <= sample < 10)
            self.assertIn('id="repeat-show-small-samples"', html)

    def test_small_first_horizon_does_not_select_later_larger_sample(self):
        rival = self.rival('V', {1: 95, 3: 99})
        rival['pair_stats']['first_win_followups'][0]['sample'] = 4
        self.assertIsNone(first_win_window_candidate(rival, 'GT', minimum_sample=5))

    def test_tail_aligned_stakes_for_one_to_five_remaining(self):
        for played in range(1, 6):
            rival = self.rival('V'+'D'*(played-1))
            line = first_win_window_candidate(rival, 'GT')[1]
            self.assertTrue(line.startswith(f'[{played+1}] {5*2**(played-1)} '))
            self.assertEqual(line.count(' --- '), 5-played)
            self.assertIn('Hasta partido 6: 95.00% (n=20)', line)

    def test_first_qualifying_horizon_not_highest_percentage(self):
        rival = self.rival('DV', {1: 60, 3: 91, 4: 100})
        line = first_win_window_candidate(rival, 'GT')[1]
        self.assertTrue(line.startswith('[3] 20 '))
        self.assertIn('Hasta partido 5: 91.00%', line)

    def test_consecutive_win_can_be_first_horizon_and_expired_ones_are_skipped(self):
        rival = self.rival('V', {1: 95, 3: 99, 5: 100})
        self.assertTrue(first_win_window_candidate(rival, 'GT')[1].startswith('[2] 80 '))
        rival['current_pair_sequence'] = 'VDD'
        line = first_win_window_candidate(rival, 'GT')[1]
        self.assertTrue(line.startswith('[4] 80 '))
        self.assertIn('Hasta partido 4: 99.00%', line)

    def test_strict_threshold_samples_and_single_victory(self):
        for sequence in ('DDD', 'VV', 'VDDDDD'):
            self.assertIsNone(first_win_window_candidate(self.rival(sequence), 'GT'))
        rival = self.rival('V', {1: 60, 5: 90})
        self.assertIsNone(first_win_window_candidate(rival, 'GT'))
        rival['pair_stats']['first_win_followups'][1].update(win_pct=95, sample=0)
        self.assertIsNone(first_win_window_candidate(rival, 'GT'))

    def test_late_first_win_and_cancellations(self):
        rival = self.rival('DDDV', {1: 60, 0: 95})
        self.assertTrue(first_win_window_candidate(rival, 'GT')[1].startswith('[5] 40 '))
        rival['pair_cancelled'] = 1
        self.assertIsNone(first_win_window_candidate(rival, 'GT'))
        rival = self.rival('V', {1: 60, 5: 100})
        rival['pair_cancelled'] = 1
        self.assertIsNone(first_win_window_candidate(rival, 'GT'))

    def test_no_fabricated_hours_and_duplicate_excluded_rows(self):
        rival = self.rival()
        rival['pair_fixtures'] = rival['pair_fixtures'][:2]
        self.assertIn('Faltan 3', first_win_window_candidate(rival, 'GT')[1])
        data = {'leagues': {'GT': {'groups': [{'recent_h2h': {'players': [
            {'player': 'A', 'rivals': [rival]}]}}]*2}}}
        html = render_first_win_window_candidates(data)
        self.assertEqual(html.count('GT A - B [2] 5'), 1)
        data['h2h_exclusions'] = [('GT', 'a', 'b')]
        self.assertNotIn('GT A - B', render_first_win_window_candidates(data))

    def test_latest_win_requires_strictly_more_than_fifty_and_known_sample(self):
        for pct, included in [(49.99, False), (50, False), (50.01, True), (80, True)]:
            rival = self.rival('DV', {1: pct, 3: 95})
            self.assertEqual(first_win_window_candidate(rival, 'GT') is not None, included)
            rival['current_pair_sequence'] = 'DVD'
            self.assertIsNotNone(first_win_window_candidate(rival, 'GT'))
        rival = self.rival('DV', {3: 95})
        self.assertIsNone(first_win_window_candidate(rival, 'GT'))
        rival = self.rival('DV', {1: 80, 3: 95})
        rival['pair_stats']['first_win_followups'][0]['sample'] = 0
        self.assertIsNone(first_win_window_candidate(rival, 'GT'))

    def test_latest_win_candidate_has_leading_star_only_when_retained(self):
        rival = self.rival('DV', {1: 60, 3: 95})
        data = {'leagues': {'GT': {'groups': [{'recent_h2h': {'players': [
            {'player': 'A', 'rivals': [rival]}]}}]}}}
        self.assertIn('*GT A - B', render_first_win_window_candidates(data))
        rival['current_pair_sequence'] = 'DVD'
        html = render_first_win_window_candidates(data)
        self.assertIn('GT A - B', html)
        self.assertNotIn('*GT A - B', html)
