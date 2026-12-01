import unittest
from datetime import datetime, timedelta, timezone
from six_match_stats import calculate_six_match_stats, gap_band
from tests.test_h2h_analysis import perspective
from web_tracker.generate_site import matchup_win_estimates


class SixMatchTests(unittest.TestCase):
    def test_next_win_uses_exact_next_match_without_sliding_after_victory(self):
        records = self.history(sequence='DDVDDD')[-6:]
        result = calculate_six_match_stats(records, datetime(2026, 9, 3, tzinfo=timezone.utc),
                                          pair=('GT', 'david', 'fox'))
        self.assertEqual([(r['initial_without_win'], r['sample'], r['win_pct'])
                          for r in result['next_win_rows']], [(0, 1, 0), (1, 1, 0), (2, 1, 100)])

    def test_pair_horizons_include_first_series_and_condition_on_no_win(self):
        records = self.history(sequence="DDDDVD")[-6:]
        payload = calculate_six_match_stats(records, datetime(2026, 9, 3, tzinfo=timezone.utc),
                                            minimum_prior=1000, pair=("GT", "david", "fox"))
        lookup = {(r["league"], r["initial_without_win"], r["horizon"]): r
                  for r in payload["pair_horizons"]}
        self.assertEqual(matchup_win_estimates("GT", {"played": 4, "wins": 0}, lookup, 1000),
                         ["—", "100.00% (n=1)", "100.00% (n=1)"])
        self.assertFalse(any(r['sample'] for r in payload['conditional_horizons']))

    def test_unfiltered_pair_counts_early_wins_but_not_unobserved_failures(self):
        for sequence, expected in [('V', [1, 1, 1]), ('DDDD', [1, 0, 0])]:
            records = self.history(sequence=sequence)[-len(sequence):]
            payload = calculate_six_match_stats(records, datetime(2026, 9, 3, tzinfo=timezone.utc),
                                                pair=("GT", "david", "fox"))
            rows = [r for r in payload['pair_horizons'] if r['initial_without_win'] == 0]
            self.assertEqual([r['sample'] for r in rows], expected)

    def test_pair_samples_exclude_other_pairs_and_reverse_direction(self):
        reference = datetime(2026, 9, 3, tzinfo=timezone.utc)
        records = self.history(sequence="DDDDDV")
        others = [dict(r, player_key="other", rival_key="opponent",
                       match_id="other-" + str(r["match_id"]))
                  for r in self.history(sequence="VVVVVV")]
        reverse = [dict(r, player_key="fox", rival_key="david") for r in records]
        isolated = calculate_six_match_stats(records, reference)
        scoped = calculate_six_match_stats(records + others + reverse, reference,
                                           pair=("GT", "david", "fox"))
        self.assertEqual(scoped, isolated)

    def test_row_estimates_use_pair_history_and_conditioned_horizons(self):
        payload = calculate_six_match_stats(self.history(sequence="DDDDVD"), datetime(2026, 9, 3, tzinfo=timezone.utc))
        lookup = {(r["league"], r["initial_without_win"], r["horizon"]): r
                  for r in payload["pair_horizons"]}
        rival = {"played": 2, "wins": 0, "losses": 2,
                 "historical_played": 22, "historical_wins": 9, "historical_losses": 13}
        self.assertEqual(matchup_win_estimates("GT", rival, lookup, 20),
                         ["0.00% (n=1)", "100.00% (n=1)", "100.00% (n=1)"])
        self.assertEqual(matchup_win_estimates("GT", dict(rival, played=6), lookup, 20), ["—"] * 3)
        self.assertEqual(matchup_win_estimates("GT", dict(rival, wins=1), lookup, 20), ["—"] * 3)

    def test_gap_boundaries_and_balanced_pair_use_only_prior_results(self):
        self.assertEqual(gap_band(42, 40, 100), 1)
        self.assertEqual(gap_band(40, 45, 100), 1)
        self.assertEqual(gap_band(39, 45, 100), 0)
        self.assertEqual(gap_band(45, 40, 100), 1)
        self.assertEqual(gap_band(46, 40, 100), 2)
        self.assertEqual(gap_band(55, 40, 100), 2)
        self.assertEqual(gap_band(56, 40, 100), 3)
        records = self.history(sequence="DDDDDV")
        records[19]["result"] = "E"  # A:45%, B:50%, gap -5 pp before the series.
        payload = calculate_six_match_stats(records, datetime(2026, 9, 3, tzinfo=timezone.utc))
        samples = [r for r in payload["gap_horizons"] if r["threshold"] == 40 and r["horizon"] == 6]
        self.assertEqual(sum(r["sample"] for r in samples), 1)
        row = next(r for r in samples if r["sample"])
        self.assertIn("Equilibrados", row["band"])
        self.assertEqual(row["win_pct"], 100)
        conditional = [r for r in payload["gap_rows"] if r["threshold"] == 40 and r["initial_without_win"] == 5]
        self.assertEqual(sum(r["sample"] for r in conditional), 1)

    def test_first_four_five_six_use_prefix_not_later_victories(self):
        reference = datetime(2026, 9, 3, tzinfo=timezone.utc)
        for sequence, expected in [("DDDDVD", [0, 100, 100]), ("DDDDDV", [0, 0, 100]),
                                   ("DDDVDD", [100, 100, 100])]:
            result = calculate_six_match_stats(self.history(sequence=sequence), reference)
            rows = [r for r in result["horizons"] if r["threshold"] == 40]
            self.assertEqual([r["win_pct"] for r in rows], expected)
            self.assertTrue(all(r["sample"] == 1 for r in rows))
            self.assertEqual([r["without_win_pct"] for r in rows], [100 - v for v in expected])

    def history(self, wins=9, sequence="DEDEDD"):
        start = datetime(2026, 9, 1, tzinfo=timezone.utc)
        records = [perspective(i, "V" if i < wins else "D",
                               timestamp=(start + timedelta(minutes=i)).isoformat()) for i in range(20)]
        records += [perspective(20+i, result, timestamp=(start + timedelta(days=1, minutes=i)).isoformat())
                    for i, result in enumerate(sequence)]
        return records

    def row(self, payload, threshold, k):
        return next(r for r in payload["rows"] if r["threshold"] == threshold and r["initial_without_win"] == k)

    def test_all_six_conditions_deduplicated_no_future_leakage(self):
        records = self.history()
        result = calculate_six_match_stats(records + records, datetime(2026, 9, 3, tzinfo=timezone.utc))
        self.assertEqual(result["complete_series"], 1)
        for threshold in (35, 40):
            for k in range(6):
                row = self.row(result, threshold, k)
                self.assertEqual((row["sample"], row["zero_wins"], row["remaining_win_pct"]), (1, 1, 0))

    def test_strict_threshold_and_conditional_denominator(self):
        result = calculate_six_match_stats(self.history(8, "DEVDDD"), datetime(2026, 9, 3, tzinfo=timezone.utc))
        self.assertEqual(self.row(result, 40, 0)["sample"], 0)
        for k in (0, 1, 2):
            row = self.row(result, 35, k)
            self.assertEqual((row["sample"], row["remaining_win_pct"]), (1, 100))
        self.assertEqual(self.row(result, 35, 3)["sample"], 0)

    def test_open_and_incomplete_series_excluded(self):
        records = self.history()
        reference = datetime(2026, 9, 2, 0, 20, tzinfo=timezone.utc)
        self.assertEqual(calculate_six_match_stats(records, reference)["complete_series"], 0)
        self.assertEqual(calculate_six_match_stats(records[:-1], datetime(2026, 9, 3, tzinfo=timezone.utc))["complete_series"], 0)


if __name__ == "__main__":
    unittest.main()
