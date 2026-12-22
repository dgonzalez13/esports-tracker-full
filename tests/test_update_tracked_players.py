import unittest
import uuid
import json
from unittest.mock import Mock, patch
import requests
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from update_tracked_players import (
    FixtureGroup, parse_eadriatic_fixture_groups, parse_gt_fixture_groups, fetch_eadriatic_groups, calendar_groups,
    gt_target_start, rewrite_tracked_players, select_gt_group, select_stream_group,
    fetch_gt_groups, update_groups,
)


class EadriaticCalendarTests(unittest.TestCase):
    def setUp(self):
        self.ref = datetime(2026, 12, 21, 13, 20, tzinfo=ZoneInfo('Europe/Madrid'))
        rows = []
        for number, hhmm in enumerate(('12:15', '12:35', '15:00', '15:20'), 89):
            for i in range(5):
                rows.append(dict(round=f'FC27 R{number}', player=f'P{number}-{i}',
                                 rival=f'P{number}-{(i+1)%5}', timestamp_utc=f'2026-12-21T{hhmm}:00+01:00'))
        self.source = dict(updated_at=self.ref.isoformat(), records=rows)
        self.payload = {'sources': {'EADRIATIC': self.source}}

    @patch('update_tracked_players.update_groups', return_value={})
    def test_select_just_eadriatic(self, update):
        from update_tracked_players import main
        main(['--league', 'EADRIATIC', '--gt-group-1', 'C', '--gt-group-2', 'C',
              '--eadriatic-group-1', 'C', '--eadriatic-group-2', 'N'])
        self.assertEqual(update.call_args.args[0], {('EADRIATIC', 1): 'C', ('EADRIATIC', 2): 'N'})

    @patch('update_tracked_players.fetch_eadriatic_html')
    def test_calendar_refresh_reused_without_requesting_home_again(self, fetch):
        path = Mock()
        path.read_text.return_value = json.dumps(self.payload)
        groups = fetch_eadriatic_groups(self.ref, path)
        fetch.assert_not_called()
        for index in (1, 2):
            for mode, num in [('C', 88 + index), ('N', 90 + index)]:
                self.assertEqual(select_stream_group(groups, index, mode, self.ref).source_id,
                                 f'eadriatic:FC27 R{num}')

    @patch('update_tracked_players.fetch_eadriatic_html', side_effect=ValueError('stale home'))
    def test_stale_home_falls_back_to_today_only(self, fetch):
        path = Mock()
        self.source['error'] = 'stale'
        path.read_text.return_value = json.dumps(self.payload)
        self.assertEqual(len(fetch_eadriatic_groups(self.ref, path)), 4)
        self.source['updated_at'] = '2026-12-16T10:00:00Z'
        path.read_text.return_value = json.dumps(self.payload)
        with self.assertRaises(RuntimeError):
            fetch_eadriatic_groups(self.ref, path)

    def test_wrong_date_and_incomplete_schedule_are_not_used(self):
        self.source['records'] = self.source['records'][2:]
        self.assertEqual(calendar_groups(self.payload, self.ref), [])
        for r in self.source['records']:
            r['timestamp_utc'] = '2026-12-16T10:00:00Z'
        self.assertEqual(calendar_groups(self.payload, self.ref), [])


class StreamSelectionTests(unittest.TestCase):
    """Both leagues run two interleaved five-player streams back to back rather
    than on a fixed daily clock, so selection is based on chronological
    alternation (stream 1, 2, 1, 2, ...), not an assumed hour-of-day grid."""

    def _groups(self, count=6, start_hour=6):
        base = datetime(2026, 8, 29, start_hour, tzinfo=timezone.utc)
        return [
            FixtureGroup(
                base + timedelta(hours=i),
                (f"P{i}a", f"P{i}b", f"P{i}c", f"P{i}d", f"P{i}e"),
                f"g{i}",
            )
            for i in range(count)
        ]

    def test_selects_alternating_streams_for_current_and_next(self):
        groups = self._groups()
        reference = groups[2].start_local + timedelta(minutes=30)
        self.assertEqual(select_stream_group(groups, 1, "C", reference).source_id, "g2")
        self.assertEqual(select_stream_group(groups, 2, "C", reference).source_id, "g1")
        self.assertEqual(select_stream_group(groups, 1, "N", reference).source_id, "g4")
        self.assertEqual(select_stream_group(groups, 2, "N", reference).source_id, "g3")

    def test_raises_when_no_group_available_on_requested_side(self):
        groups = self._groups()
        reference = groups[0].start_local - timedelta(hours=1)
        with self.assertRaises(RuntimeError):
            select_stream_group(groups, 1, "C", reference)
        with self.assertRaises(RuntimeError):
            select_stream_group(groups, 2, "C", reference)


class GTSelectionTests(unittest.TestCase):
    def test_current_and_next_follow_the_two_fixed_gt_schedules(self):
        reference = datetime(2026, 9, 2, 5, 30, tzinfo=timezone.utc)  # 07:30 Madrid
        self.assertEqual(gt_target_start(1, "C", reference).strftime("%d %H:%M"), "02 05:00")
        self.assertEqual(gt_target_start(1, "N", reference).strftime("%d %H:%M"), "02 13:00")
        self.assertEqual(gt_target_start(2, "C", reference).strftime("%d %H:%M"), "02 06:00")
        self.assertEqual(gt_target_start(2, "N", reference).strftime("%d %H:%M"), "02 14:00")

    def test_before_six_group_two_current_is_previous_day_at_22(self):
        reference = datetime(2026, 9, 2, 3, 30, tzinfo=timezone.utc)  # 05:30 Madrid
        self.assertEqual(gt_target_start(2, "C", reference).strftime("%d %H:%M"), "01 22:00")
        self.assertEqual(gt_target_start(2, "N", reference).strftime("%d %H:%M"), "02 06:00")

    def test_selects_nearest_scheduled_group_not_chronological_parity(self):
        target = datetime(2026, 9, 2, 13, 0, tzinfo=ZoneInfo("Europe/Madrid"))
        groups = [
            FixtureGroup(target - timedelta(hours=1), ("X1", "X2", "X3", "X4", "X5"), "noise"),
            FixtureGroup(target, ("A", "B", "C", "D", "E"), "expected"),
            FixtureGroup(target + timedelta(hours=1), ("Y1", "Y2", "Y3", "Y4", "Y5"), "noise-2"),
        ]
        self.assertEqual(select_gt_group(groups, target).source_id, "expected")


class ParserTests(unittest.TestCase):
    def test_gt_groups_fixtures_by_season_and_requires_five_players(self):
        fixtures = []
        names = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"]
        for index, (a, b) in enumerate(zip(names, names[1:] + names[:1])):
            fixtures.append({
                "seasonId": 42,
                "kickoff": f"2026-08-29T03:{index * 5:02d}:00Z",
                "participants": [
                    {"participant": {"player": {"nickname": a}}},
                    {"participant": {"player": {"nickname": b}}},
                ],
            })
        groups = parse_gt_fixture_groups(fixtures)
        self.assertEqual(len(groups), 1)
        self.assertEqual(set(groups[0].players), set(names))
        self.assertEqual(groups[0].start_local.strftime("%H:%M"), "05:00")

    def test_eadriatic_extracts_five_players_without_results(self):
        rows = "".join(
            f'<tr data-match-href="/{i}"><td>Team ({a})</td><td>-</td><td>Team ({b})</td></tr>'
            for i, (a, b) in enumerate([
                ("Alpha", "Beta"), ("Gamma", "Delta"), ("Epsilon", "Alpha")
            ])
        )
        html = (
            '<span class="fg-heading">FC26 R1(TEST)29.08.2026</span>'
            '<span class="time-heading">07:00</span><table>' + rows + '</table>'
        )
        groups = parse_eadriatic_fixture_groups(html, datetime(2026, 8, 29, tzinfo=timezone.utc))
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].players, ("Alpha", "Beta", "Gamma", "Delta", "Epsilon"))


class GTRequestTests(unittest.TestCase):
    def response(self, status, data=None):
        response = requests.Response()
        response.status_code = status
        response.url = 'https://api.gtleagues.com/api/fixtures'
        response._content = json.dumps(data or []).encode()
        return response

    def test_transient_forbidden_retries_same_page_then_completes(self):
        get = Mock(side_effect=[self.response(200, [{}] * 50),
                                self.response(403), self.response(200)])
        sleep = Mock()
        self.assertEqual(fetch_gt_groups([datetime.now(timezone.utc)], get=get, sleep=sleep), [])
        self.assertEqual([call.kwargs['params']['offset'] for call in get.call_args_list], [0, 50, 50])
        sleep.assert_called_once_with(2)

    def test_persistent_forbidden_is_bounded_and_preserves_file(self):
        get = Mock(return_value=self.response(403))
        sleep = Mock()
        path = Path(__file__).parent / '.tmp' / f'gt-retry-{uuid.uuid4().hex}.txt'
        path.parent.mkdir(exist_ok=True)
        try:
            path.write_text('original selections', encoding='utf-8')
            with patch('update_tracked_players.fetch_gt_groups', side_effect=lambda targets:
                       fetch_gt_groups(targets, get=get, sleep=sleep)):
                with self.assertRaisesRegex(RuntimeError, 'HTTP 403'):
                    update_groups({('GT', 1): 'C'}, path=path)
            self.assertEqual(path.read_text(encoding='utf-8'), 'original selections')
        finally:
            path.unlink(missing_ok=True)
        self.assertEqual(get.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 5])

    def test_connection_timeout_and_server_errors_retry(self):
        for error in (requests.Timeout('timeout'), requests.ConnectionError('connection'), self.response(503)):
            get = Mock(side_effect=[error, self.response(200)])
            self.assertEqual(fetch_gt_groups([datetime.now(timezone.utc)], get=get, sleep=Mock()), [])
            self.assertEqual(get.call_count, 2)

    def test_other_client_errors_fail_without_retry(self):
        get, sleep = Mock(return_value=self.response(400)), Mock()
        with self.assertRaises(requests.HTTPError):
            fetch_gt_groups([datetime.now(timezone.utc)], get=get, sleep=sleep)
        get.assert_called_once()
        sleep.assert_not_called()

    def test_invalid_payload_is_not_accepted(self):
        with self.assertRaisesRegex(RuntimeError, 'non-list'):
            fetch_gt_groups([datetime.now(timezone.utc)],
                            get=Mock(return_value=self.response(200, {'error': 'invalid'})), sleep=Mock())


class RewriteTests(unittest.TestCase):
    def temp_path(self):
        return Path(__file__).parent / ".tmp" / f"tracked-{uuid.uuid4().hex}.txt"

    def test_replaces_four_blocks_and_preserves_directives_and_matching_star(self):
        path = self.temp_path()
        try:
            old = [f"EADRIATIC|E{i}" for i in range(1, 11)] + [f"GT|G{i}" for i in range(1, 10)] + ["GT|Keep*"]
            path.write_text("\n".join(old) + "\n\n@H2H_EXCLUDE||GT|Keep|Other\n@H2H_MIN_GAP||-5\n", encoding="utf-8")
            replacements = {
                ("EADRIATIC", 1): tuple(f"EA{i}" for i in range(1, 6)),
                ("EADRIATIC", 2): tuple(f"EB{i}" for i in range(1, 6)),
                ("GT", 1): tuple(f"GA{i}" for i in range(1, 6)),
                ("GT", 2): ("GB1", "GB2", "GB3", "GB4", "Keep"),
            }
            rewrite_tracked_players(path, replacements)
            value = path.read_text(encoding="utf-8")
            self.assertIn("GT|Keep*", value)
            self.assertIn("@H2H_EXCLUDE||", value)
            self.assertIn("@H2H_MIN_GAP||-5", value)
            self.assertEqual(len([line for line in value.splitlines() if line.startswith(("GT|", "EADRIATIC|"))]), 20)
        finally:
            path.unlink(missing_ok=True)

    def test_refuses_incomplete_or_duplicate_groups_without_writing(self):
        path = self.temp_path()
        try:
            original = "\n".join([f"EADRIATIC|E{i}" for i in range(10)] + [f"GT|G{i}" for i in range(10)]) + "\n"
            path.write_text(original, encoding="utf-8")
            with self.assertRaises(RuntimeError):
                rewrite_tracked_players(path, {("GT", 1): ("A", "A", "B", "C", "D")})
            self.assertEqual(path.read_text(encoding="utf-8"), original)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
