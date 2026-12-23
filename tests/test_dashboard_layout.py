import unittest

from web_tracker.generate_site import render_page


class DashboardLayoutTest(unittest.TestCase):
    def test_draw_panel_and_collapsed_tables(self):
        page = render_page({}, {})
        for key in ('draw-dashboard', 'underdog-matchups', 'recent-group-h2h', 'first-win-followups'):
            self.assertIn(f'<details class="dashboard-section match-panel dashboard-fold" id="{key}">', page)
        draws = page.split('id="draw-dashboard">')[1].split('id="team-statistics"')[0]
        for key in ('draw-series-pairs', 'draw-candidates', 'draw-time-blocks'):
            self.assertIn(f'id="{key}"', draws)
        self.assertIn('Primer acierto por turno', draws)
        self.assertNotIn('Candidatos a repetir victoria', draws)
