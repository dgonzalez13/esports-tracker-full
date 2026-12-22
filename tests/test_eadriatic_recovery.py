from datetime import date
import unittest
from unittest.mock import Mock, patch
from pathlib import Path

import eadriatic_recovery as recovery
from tests.test_eadriatic_saved_results import HTML, official_copy
from tests.test_match_history import workspace_tempdir
from eadriatic_saved_results import parse_saved_results


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.rows = parse_saved_results(HTML, 'test.html')
        self.day = date(2026, 10, 19)

    def test_mobile_same_match_as_html(self):
        incoming = recovery.event(['13309679', '2026-10-19T15:45:00Z',
                                   'Real Sociedad (Cleo) Esports', 'Sevilla (Eric)', '3-2'], 'chrome_mobile')
        self.assertEqual(recovery.select_new(self.rows, incoming), ([], []))
        self.assertEqual(recovery.select_new([], incoming + incoming), (incoming, []))

    def test_utc_midnight_and_invalid_input(self):
        fields = ['222', '2026-10-18T22:45:00Z', 'Paris (Cleo)', 'Bayern (Eric)', '2-2']
        self.assertEqual(recovery.local_day(recovery.event(fields, 'test')[0]), self.day)
        for value in ('VS', 'cancelled', '3-2 HT'):
            with self.assertRaises(ValueError):
                recovery.event(fields[:-1] + [value], 'test')

    def test_same_opponent_with_changed_name_does_not_duplicate(self):
        incoming = official_copy(parse_saved_results(HTML.replace('Cleo', 'Other'), 'test'))
        self.assertEqual(recovery.select_new(self.rows, incoming), ([], ['eadriatic:44449481']))

    def test_nearby_kickoff_and_score_conflicts(self):
        for changed in (HTML.replace('15:45', '15:50'), HTML.replace('3-2', '1-1')):
            incoming = official_copy(parse_saved_results(changed, 'test'))
            self.assertEqual(recovery.select_new(self.rows, incoming), ([], ['eadriatic:44449481']))

    def test_no_copy_to_wrong_date_and_repeat_is_stable(self):
        with workspace_tempdir() as folder:
            root = Path(folder)
            recovery.rebuild(self.rows, {self.day, self.day + recovery.DAY}, root)
            files = list(root.glob('*.txt'))
            self.assertEqual([p.name for p in files], ['20261019_eadriatic_player_stats.txt'])
            before = files[0].read_bytes()
            recovery.rebuild([], {self.day}, root)
            recovery.rebuild(self.rows, {self.day}, root)
            self.assertEqual(files[0].read_bytes(), before)

    def test_official_retries_wrong_date(self):
        with patch.object(recovery.requests, 'Session'), patch.object(recovery.time, 'sleep'), \
                patch.object(recovery, 'season_pages', return_value=[('page', {self.day}, None)]), \
                patch.object(recovery, 'request_day', return_value='page'), \
                patch.object(recovery, 'parse_history_records', side_effect=[
                    [dict(r, timestamp_utc='2026-10-18T11:00:00Z') for r in self.rows], self.rows]):
            self.assertEqual(list(recovery.official({self.day})), self.rows)

    @patch('eadriatic_leagues.time.sleep')
    def test_season_switch_uses_same_session_and_does_not_assume_latest(self, sleep):
        field = "leaguePageContent.imhpc.filterOuterSeasonID"

        def page(season, day):
            options = ''.join(f'<option value="{i}" {"selected" if i == season else ""}>S{i}</option>'
                              for i in [1, 2, 3])
            return Mock(text=f'<form action="/index-set.html"><select name="{field}">{options}</select></form>'
                        f'<form class="match-hub-league-home-form"><button value="year2026_month12_day{day}">'
                        '</button></form>')

        session = Mock()
        session.get.return_value = page(1, 16)
        session.post.side_effect = [page(3, 30), page(2, 22), page(1, 16)]
        days = {date(2026, 12, 16), date(2026, 12, 22)}
        pages = list(recovery.season_pages(session, days))
        self.assertEqual([dates for _, dates, _ in pages], [{max(days)}, {min(days)}])
        self.assertEqual([call.kwargs['data'][field] for call in session.post.call_args_list],
                         ['3', '2', '1'])

    @patch('eadriatic_leagues.time.sleep')
    def test_transition_day_is_retrieved_from_both_seasons(self, sleep):
        def page(current, other):
            menu = '<form action="/index-set.html"><select name="leaguePageContent.imhpc.filterOuterSeasonID">'
            options = ''.join(f'<option value="{i}" {"selected" if i == current else ""}>S{i}</option>'
                              for i in [1, 2])
            buttons = ''.join(f'<button value="year2026_month07_day{d}"></button>' for d in [16, other])
            return Mock(text=menu + options + '</select></form><form class="match-hub-league-home-form">'
                        + buttons + '</form>')
        session = Mock()
        session.get.return_value = page(1, 15)
        session.post.side_effect = [page(1, 15), page(2, 17), page(1, 15)]
        pages = list(recovery.season_pages(session, {date(2026, 7, 16)}))
        self.assertEqual([season for _, _, season in pages], ['2', '1'])

    def test_final_only_and_pagination(self):
        item = dict(id='123', league={'id': '33440'}, sport_id='1', time_status='3',
                    time='1770000000', home={'name': 'Lyon (Eric)'}, away={'name': 'Paris (Cleo)'}, ss='2-3')
        pages = [Mock(json=Mock(return_value=dict(success=1, pager=dict(page=i, per_page=1, total=2),
                                                  results=[row])))
                 for i, row in enumerate([dict(item, time_status='1'), item], 1)]
        with patch.object(recovery.time, 'sleep'):
            rows = recovery.api_day(self.day, 'fake', Mock(side_effect=pages))
        self.assertEqual([r['result'] for r in rows], ['D', 'V'])

    def test_token_not_in_exception(self):
        with self.assertRaisesRegex(RuntimeError, 'BetsAPI') as error:
            recovery.api_day(self.day, 'secret', Mock(side_effect=recovery.requests.Timeout('secret')))
        self.assertNotIn('secret', str(error.exception))
