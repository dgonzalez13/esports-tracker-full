from pathlib import Path
import unittest
from unittest.mock import patch

from history_query import load_history
from match_history import load_records, write_records_atomic
from monthly_history import backup_history, history_files, monthly_folder, write_months
from tests.test_eadriatic_saved_results import HTML, parse_saved_results
from tests.test_match_history import workspace_tempdir


class MonthlyHistoryTests(unittest.TestCase):
    def setUp(self):
        self.rows = parse_saved_results(HTML, 'first.html')
        self.next_month = parse_saved_results(HTML.replace('2026-10-19T15:45', '2026-10-31T23:45')
                                              .replace('13309679', '13309680'), 'second.html')

    def test_roundtrip_madrid_midnight_backup_and_missing_file(self):
        with workspace_tempdir() as root:
            path = Path(root) / 'eadriatic/data/match_history.jsonl'
            write_months(monthly_folder(path), self.rows)
            write_records_atomic(path, self.rows + self.next_month)
            self.assertEqual([x.name for x in history_files(path)], ['2026-10.jsonl', '2026-11.jsonl'])
            self.assertEqual(load_records(path), self.rows + self.next_month)
            self.assertEqual(load_history(path), self.rows + self.next_month)
            backup = Path(root) / 'backup.jsonl'
            backup_history(path, backup)
            self.assertEqual(load_records(backup), self.rows + self.next_month)
            history_files(path)[0].unlink()
            with self.assertRaises(ValueError):
                load_history(path)

    def test_rollback_on_index_failure_and_checksum(self):
        with workspace_tempdir() as root:
            path = Path(root) / 'eadriatic/data/match_history.jsonl'
            write_months(monthly_folder(path), self.rows)
            from os import replace
            def fail_index(src, dst):
                if dst.name == 'index.json':
                    raise OSError('simulated failure')
                replace(src, dst)
            with patch('monthly_history.os.replace', side_effect=fail_index):
                with self.assertRaises(OSError):
                    write_records_atomic(path, self.rows + self.next_month)
            self.assertEqual(load_records(path), self.rows)
            history_files(path)[0].write_bytes(b'invalid')
            with self.assertRaises(ValueError):
                load_records(path)
