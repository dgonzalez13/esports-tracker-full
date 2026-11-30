from datetime import datetime, timezone
import unittest

from tests.test_six_match_stats import SixMatchTests
from tests.test_historical_pair_series import ArchiveSeriesTests
from tests.test_underdog_matchups import UnderdogMatchupTests
from six_match_stats import calculate_six_match_stats
from web_tracker.generate_site import render_draw_series_pairs, render_page


class DrawSeriesTests(unittest.TestCase):
    def test_first_draw_active_sequence_deadline_and_schedule(self):
        data, rival = UnderdogMatchupTests().data(sequence='VD', stats={
            'complete_series': 10, 'draw_series': 9,
            'draw_horizons': [dict(initial_without_draw=2, horizon=h, sample=3, draw_pct=200/3)
                              for h in (4, 5, 6)]})
        rival['pair_fixtures'] = [{'timestamp': '2026-11-30T11:15:00+00:00', 'started': True}]
        html = render_draw_series_pairs(data)
        self.assertIn('A por su primer empate', html)
        self.assertIn('>VD<', html)
        self.assertIn('[3]', html)
        self.assertIn('12:15 (sin resultado)', html)
        self.assertEqual(html.count('66.67% (n=3)'), 3)
        rival['current_pair_sequence'] = 'VE'
        self.assertNotIn('<td>David</td>', render_draw_series_pairs(data))
        rival['current_pair_sequence'] = 'VVDDDD'
        self.assertNotIn('<td>David</td>', render_draw_series_pairs(data))
        rival['current_pair_sequence'] = 'VVDDD'
        rival['pair_cancelled'] = 1
        self.assertNotIn('<td>David</td>', render_draw_series_pairs(data))

    def test_conditional_draw_samples_ignore_early_draws_and_unknown_failures(self):
        result = ArchiveSeriesTests().stats('', {
            '2026-08-29': 'EVVVVV', '2026-08-30': 'VVVEVV',
            '2026-08-31': 'VVVVVV', '2026-09-01': 'VVV',
        })
        row = next(r for r in result['draw_horizons']
                   if r['initial_without_draw'] == 2 and r['horizon'] == 6)
        self.assertEqual(row['sample'], 2)
        self.assertEqual(row['draw_pct'], 50)
        detailed = calculate_six_match_stats(SixMatchTests().history(sequence='VVVEVV')[-6:],
            datetime(2026, 9, 3, tzinfo=timezone.utc), pair=('GT', 'david', 'fox'))
        row = next(r for r in detailed['draw_horizons']
                   if r['initial_without_draw'] == 2 and r['horizon'] == 6)
        self.assertEqual((row['sample'], row['draw_pct']), (1, 100))

    def test_aggregate_draw_totals_do_not_invent_prefix_or_double_count(self):
        for seq in ('', 'VE'):
            result = ArchiveSeriesTests().stats(seq, {
                '2026-09-01': {'W': 4, 'D': 2, 'L': 0, 'seq': []}})
            row = next(r for r in result['draw_horizons']
                       if r['initial_without_draw'] == 0 and r['horizon'] == 6)
            self.assertEqual((row['sample'], row['draw_pct']), (1, 100))
            later = next(r for r in result['draw_horizons']
                         if r['initial_without_draw'] == 2 and r['horizon'] == 6)
            self.assertEqual(later['sample'], 0)

    def test_only_exactly_six_closed_matches_count_and_multiple_draws_count_once(self):
        for seq, total, draws in [('EEEEEE', 1, 1), ('VVVVVV', 1, 0),
                                  ('EEEEE', 0, 0), ('EEEEEEE', 0, 0)]:
            records = SixMatchTests().history(sequence=seq)[-len(seq):]
            result = calculate_six_match_stats(records, datetime(2026, 9, 3, tzinfo=timezone.utc),
                                              pair=('GT', 'david', 'fox'))
            self.assertEqual((result['complete_series'], result['draw_series']), (total, draws))

    def test_archive_totals_ordered_sequences_and_details_do_not_duplicate(self):
        result = ArchiveSeriesTests().stats('EE', {
            '2026-09-01': 'EEEEEE',
            '2026-09-02': {'W': 4, 'D': 2, 'L': 0, 'seq': []},
            '2026-09-03': 'VVVVVV',
        })
        self.assertEqual(result['complete_series'], 3)
        self.assertEqual(result['draw_series'], 2)

    def test_strict_threshold_no_minimum_no_schedule_or_win_filter(self):
        for total, draws, shown in [(5, 4, False), (6, 5, True), (0, 0, False), (1, 1, True)]:
            data, _ = UnderdogMatchupTests().data(sequence='V', stats={
                'complete_series': total, 'draw_series': draws})
            html = render_draw_series_pairs(data)
            self.assertEqual('<td>David</td>' in html, shown)

    def test_reverse_pair_and_duplicate_groups_count_once_exclusions_respected(self):
        data, rival = UnderdogMatchupTests().data(stats={'complete_series': 10, 'draw_series': 9})
        group = data['leagues']['GT']['groups'][0]
        group['recent_h2h']['players'].append({'player': 'Fox', 'rivals': [dict(rival, rival='David')]})
        data['leagues']['GT']['groups'] *= 2
        html = render_draw_series_pairs(data)
        self.assertEqual(html.count('90.00%'), 1)
        self.assertIn('id="draw-series-pairs"', render_page({}, {}))
        data['h2h_exclusions'] = [('GT', 'fox', 'david')]
        self.assertNotIn('90.00%', render_draw_series_pairs(data))
        data.pop('h2h_exclusions')
        data['excluded_player_keys'] = [('GT', 'fox')]
        self.assertNotIn('90.00%', render_draw_series_pairs(data))


if __name__ == '__main__':
    unittest.main()
