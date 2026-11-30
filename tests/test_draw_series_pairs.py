from datetime import datetime, timezone
import unittest

from tests.test_six_match_stats import SixMatchTests
from tests.test_historical_pair_series import ArchiveSeriesTests
from tests.test_underdog_matchups import UnderdogMatchupTests
from six_match_stats import calculate_six_match_stats
from web_tracker.generate_site import render_draw_series_pairs, render_page


class DrawSeriesTests(unittest.TestCase):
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
