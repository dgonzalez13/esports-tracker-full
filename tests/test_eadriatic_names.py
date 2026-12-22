import unittest
from datetime import datetime, timezone

from eadriatic_leagues import parse_history_records
from eadriatic_saved_results import event_records
from eadriatic_names import display_name
from selected_players import parse_tracked_player_line
from tests.test_eadriatic_saved_results import HTML, official_copy
from eadriatic_saved_results import parse_saved_results, reconcile_saved_sources
from match_history import MatchHistoryError


class EadriaticNamesTests(unittest.TestCase):
    def test_typo_and_case_preserve_both_raw_labels(self):
        rows = event_records('123', datetime(2026, 8, 1, tzinfo=timezone.utc),
                             ['Martix', 'SPARTAN'], ['A', 'B'], 2, 1, 'sample', 'url')
        self.assertEqual([r['player'] for r in rows], ['Matrix', 'Spartan'])
        self.assertEqual(rows[1]['source_rival'], 'Martix')
        self.assertEqual(rows[1]['source_player'], 'SPARTAN')
        self.assertTrue(rows[0]['perspective_id'].endswith(':matrix'))
        self.assertEqual(display_name('Spiderman'), 'Spiderman')
        self.assertEqual(display_name('Michael'), 'Michael')

    def test_mapped_import_does_not_restore_wrong_name(self):
        manual = parse_saved_results(HTML, 'in.html')
        official = official_copy(parse_saved_results(HTML.replace('Cleo', 'Beckham'), 'official'))
        for row in official:
            prev = next(x for x in manual if x['home_away'] == row['home_away'])
            row['alternate_sources'] = [dict(prev, verified_name_mapping=True)]
        self.assertEqual(len(reconcile_saved_sources(official + manual)), 2)
        with self.assertRaises(MatchHistoryError):
            reconcile_saved_sources(official + parse_saved_results(HTML.replace('3-2', '1-1'), 'bad'))
        other = parse_saved_results(HTML.replace('13309679', '13309680').replace('15:45', '18:45'), 'new')
        self.assertEqual(len(reconcile_saved_sources(official + other)), 4)

    def test_tracked_and_excluded_players_only_in_eadriatic(self):
        row = parse_tracked_player_line('EADRIATIC|Donatelo*')
        self.assertEqual(row['player_key'], 'donatello')
        self.assertFalse(row['bettable'])
        self.assertEqual(parse_tracked_player_line('GT|Donatelo')['player'], 'Donatelo')

    def test_dated_rows_require_confirmation_before_moving_to_other_day(self):
        html = """
        <form class="match-hub-league-home-form">
        <input name="leaguePageContent.imhpc.previousFilterDateCode" value="year2026_month05_day28">
        </form>
        <span class="fg-heading">FC26 SEASON 7</span>
        <span class="time-heading">01:00</span>
        <table><tr data-match-href="/match/12.html"><td>Odin (A esport)</td>
        <td>1 - 2</td><td>Eric (B esport)</td></tr></table>
        <span class="fg-heading">FC26 R199(INTERNATIONAL)27.05.2026</span>
        <span class="time-heading">01:00</span>
        <table><tr data-match-href="/match/10.html"><td>Italy (Odin)</td>
        <td>1 - 2</td><td>Spain (Eric)</td></tr></table>"""
        rows = parse_history_records(html, 'test')
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['timestamp'][:10], '2026-05-28')
        self.assertTrue(rows[0]['group_key'].endswith('2026-05-28'))
        self.assertEqual(parse_history_records(html.replace('1 - 2', '1 - 3', 1),
                                             'test')[0]['timestamp'][:10], '2026-05-27')
