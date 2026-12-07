import unittest

from six_match_stats import complete_series_positions
from web_tracker.bet_candidates import draw_candidate
from web_tracker.generate_site import render_draw_candidates
from tests.test_bet_candidates import CandidateTests
from tests.test_underdog_matchups import UnderdogMatchupTests


class DrawCandidateTests(unittest.TestCase):
    def test_positions_count_only_the_first_draw(self):
        rival = self.rival()
        rival['pair_stats']['complete_series_positions'] = complete_series_positions(
            ['EVEEEE', 'DDDEEE', 'DDDDDE', 'VDVDVD'])
        line = draw_candidate(rival, 'GT')[2]
        self.assertIn('Primer E por partido en series completas de 6 (n=4): '
                      '1: 25.00% | 2: 0.00% | 3: 0.00% | 4: 25.00% | '
                      '5: 0.00% | 6: 25.00% | Ningún E: 25.00%', line)

    def rival(self, played=2):
        rival = CandidateTests().rival()
        rival['current_pair_sequence'] = 'V' * played
        rival['pair_stats'].update(complete_series=10, draw_series=9,
            draw_horizons=[dict(initial_without_draw=played, horizon=h, sample=9, draw_pct=90)
                           for h in (4, 5, 6)])
        return rival

    def test_uses_sixth_deadline_even_when_earlier_deadlines_qualify(self):
        rival = self.rival()
        rival['pair_stats']['draw_horizons'][-1].update(draw_pct=95, sample=12)
        result = draw_candidate(rival, 'GT')
        self.assertEqual(result[0], 6)
        self.assertIn('E del 3 al 6', result[2])
        self.assertIn('95.00% (n=12)', result[2])
        self.assertIn('Al menos un E en 6: 90.00% (n=10)', result[2])
        self.assertEqual(result[2].count(' --- '), 3)
        rival['pair_stats']['draw_horizons'][-1]['draw_pct'] = 80
        self.assertIsNone(draw_candidate(rival, 'GT'))

    def test_no_draw_yet_known_sample_and_available_deadline_required(self):
        rival = self.rival()
        rival['current_pair_sequence'] = 'VE'
        self.assertIsNone(draw_candidate(rival, 'GT'))
        rival = self.rival(5)
        self.assertEqual(draw_candidate(rival, 'GT')[0], 6)
        rival['pair_cancelled'] = 1
        self.assertIsNone(draw_candidate(rival, 'GT'))
        rival = self.rival()
        rival['pair_stats']['draw_series'] = 8
        self.assertIsNone(draw_candidate(rival, 'GT'))
        rival['pair_stats']['draw_series'] = 9
        for row in rival['pair_stats']['draw_horizons']:
            row['sample'] = 0
        self.assertIsNone(draw_candidate(rival, 'GT'))

    def test_calendar_recovery_and_pending_estimates(self):
        rival = self.rival()
        rival['pair_fixtures'] = []
        self.assertIsNone(draw_candidate(rival, 'GT'))
        self.assertIn('Sin calendario', draw_candidate(rival, 'EADRIATIC')[2])
        rival['calendarless_allowed'] = False
        self.assertIsNone(draw_candidate(rival, 'EADRIATIC'))
        rival['inferred_pair'] = {'estimated_fixtures': [{
            'timestamp': '2026-11-30T12:00:00+00:00', 'estimated': True, 'started': True}]}
        line = draw_candidate(rival, 'EADRIATIC')[2]
        self.assertTrue(line.startswith('[3] 13:00'))
        self.assertIn('Horario estimado', line)
        self.assertIn('pendiente de resultado', line)

    def test_render_deduplicates_both_directions_and_has_scoped_filter(self):
        data, rival = UnderdogMatchupTests().data()
        rival.update(self.rival(0))
        group = data['leagues']['GT']['groups'][0]
        group['recent_h2h']['players'].append({'player': 'Fox', 'rivals': [dict(rival, rival='David')]})
        data['leagues']['GT']['groups'] *= 2
        html = render_draw_candidates(data)
        self.assertEqual(html.count('GT David - Fox'), 1)
        self.assertIn('data-first-match="true"', html)
        self.assertEqual(html.count('class="hide-first-match"'), 1)
        self.assertIn('data-horizon="6"', html)
        self.assertNotIn('data-horizon="4"', html)
        self.assertNotIn('data-horizon="5"', html)
        self.assertIn('#draw-candidates .candidate-horizon', html)
        self.assertIn('draw-small-sample', html)
        data['h2h_exclusions'] = [('GT', 'fox', 'david')]
        self.assertNotIn('GT David - Fox', render_draw_candidates(data))


if __name__ == '__main__':
    unittest.main()
