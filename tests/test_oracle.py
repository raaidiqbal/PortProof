"""Fixed probe histories for delivery, recovery and evidence integrity."""

import json
import unittest

from portproof.oracle import evaluate, summarize


MS = 1_000_000
RUN = 41


def traffic(target="guest", stream=1, count=8):
    """One probe every 10 ms, with 1 ms transit time."""
    tx, rx = [], []
    for seq in range(count):
        start = (10 + 10 * seq) * MS
        data = dict(run=RUN, stream=stream, seq=seq, sent_ns=start)
        tx.append(dict(data, event="sent", ns=start, endpoint="uplink"))
        rx.append(dict(data, event="received", ns=start + MS, endpoint=target))
    return tx, rx


class DeliveryTests(unittest.TestCase):
    def test_streams_are_independent_of_file_order(self):
        a, b = traffic()
        c, d = traffic("host", 2)
        result = evaluate(c + a[::-1], b[::-1] + d, {1: "guest", 2: "host"}, 8, RUN)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["streams"]["1"]["lost"], 0)
        self.assertIsNone(result["streams"]["2"]["recovery_ms"])
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_duplicate_cannot_mask_loss(self):
        sent, rx = traffic()
        rx[2] = rx[1]
        result = evaluate(sent, rx, {1: "guest"}, 8, RUN)
        self.assertEqual(result["status"], "fail")
        metrics = result["streams"]["1"]
        self.assertEqual(metrics["duplicates"], 1)
        self.assertEqual(metrics["lost"], 1)

    def test_misdirected_is_also_missing_from_expected_endpoint(self):
        sent, rx = traffic()
        rx[2]["endpoint"] = "host"
        result = evaluate(sent, rx, {1: "guest"}, 8, RUN)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["streams"]["1"]["misdirected"], 1)
        self.assertEqual(result["streams"]["1"]["lost"], 1)

    def test_unexpected_copy_despite_complete_delivery(self):
        sent, rx = traffic()
        rx.append(dict(rx[0], endpoint="host"))
        result = evaluate(sent, rx, {1: "guest"}, 8, RUN)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["streams"]["1"]["misdirected"], 1)
        self.assertEqual(result["streams"]["1"]["lost"], 0)

    def test_drop_is_distinct_from_unintended_loss(self):
        sent, rx = traffic()
        safe = evaluate(sent, [], {1: "drop"}, 8, RUN)
        self.assertEqual(safe["status"], "pass")
        self.assertEqual(safe["streams"]["1"]["lost"], 0)
        leak = evaluate(sent, rx[:1], {1: "drop"}, 8, RUN)
        self.assertEqual(leak["status"], "fail")
        self.assertEqual(leak["streams"]["1"]["misdirected"], 1)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sent, self.rx = traffic()

    def trial(self, rx, ready_ms=30, budget_ms=5000, streak=3):
        return evaluate(self.sent, rx, {1: "guest"}, 8, RUN,
                        ready_ns=ready_ms * MS, budget_ms=budget_ms, streak=streak)

    def test_recovery_measured_to_first_receipt_not_last(self):
        result = self.trial(self.rx[4:])
        self.assertEqual(result["status"], "pass")
        metrics = result["streams"]["1"]
        self.assertEqual(metrics["first_recovered_seq"], 4)
        self.assertEqual(metrics["lost"], 4)
        self.assertEqual(metrics["post_recovery_lost"], 0)
        self.assertEqual(metrics["recovery_ms"], 21.0)

    def test_late_arrival_from_before_readiness_is_excluded(self):
        self.rx[1]["ns"] = 30 * MS
        result = self.trial(self.rx)
        self.assertEqual(result["streams"]["1"]["first_recovered_seq"], 2)

    def test_recovery_budget_inclusive(self):
        self.assertEqual(self.trial(self.rx, budget_ms=1)["status"], "pass")
        self.assertEqual(self.trial(self.rx, budget_ms=0.999)["status"], "fail")

    def test_gap_resets_tentative_streak(self):
        result = self.trial(self.rx[:4] + self.rx[5:])
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["streams"]["1"]["first_recovered_seq"], 5)

    def test_reordered_pair_resets_tentative_streak(self):
        self.rx[2]["ns"] = self.rx[3]["ns"] + 1
        result = self.trial(self.rx)
        self.assertEqual(result["streams"]["1"]["first_recovered_seq"], 3)

    def test_later_loss_cannot_be_erased_by_second_recovery(self):
        result = self.trial(self.rx[:5] + self.rx[6:], streak=2)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["streams"]["1"]["post_recovery_lost"], 1)

    def test_no_receipts_is_a_failed_recovery(self):
        result = self.trial([])
        self.assertEqual(result["status"], "fail")
        self.assertIsNone(result["streams"]["1"]["recovery_ms"])

    def test_not_enough_probes_to_confirm_a_streak(self):
        self.assertEqual(self.trial([], ready_ms=70)["status"], "inconclusive")

    def test_guest_outage_never_excuses_control_loss(self):
        tx, rx = traffic("host", 2)
        result = evaluate(self.sent + tx, self.rx[4:] + rx[1:],
                          {1: "guest", 2: "host"}, 8, RUN, ready_ns=30 * MS, streak=3)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["streams"]["2"]["lost"], 1)


class IntegrityTests(unittest.TestCase):
    def test_incomplete_or_repeated_sends(self):
        sent, rx = traffic()
        for tx in [[], sent[:-1], sent[1:] + [sent[1]]]:
            result = evaluate(tx, rx, {1: "guest"}, 8, RUN)
            self.assertEqual(result["status"], "inconclusive")
            self.assertTrue(result["errors"])

    def test_corrupt_probe_fields(self):
        sent, rx = traffic()
        for field, value in [
            ("seq", True), ("seq", -1), ("seq", 8), ("sent_ns", 0),
            ("run", RUN + 1), ("stream", 2), ("ns", -2), ("ns", None),
            ("event", "ready"), ("endpoint", "unknown"),
        ]:
            with self.subTest(field=field, value=value):
                row = dict(rx[0], **{field: value})
                result = evaluate(sent, [row] + rx[1:], {1: "guest"}, 8, RUN)
                self.assertEqual(result["status"], "inconclusive")

    def test_send_time_regression(self):
        sent, _ = traffic()
        sent[3]["sent_ns"] = 2
        self.assertEqual(evaluate(sent, [], {1: "drop"}, 8, RUN)["status"], "inconclusive")

    def test_bad_contract_never_passes(self):
        sent, rx = traffic()
        for setting in [dict(destinations={}), dict(destinations={1: "bogus"}),
                        dict(count=0), dict(streak=0), dict(budget_ms=float("nan"))]:
            args = dict(destinations={1: "guest"}, count=8, run=RUN)
            args.update(setting)
            self.assertEqual(evaluate(sent, rx, **args)["status"], "inconclusive")


class SummaryTests(unittest.TestCase):
    def test_nearest_rank_and_timeout_denominator(self):
        samples = [None] + list(range(20, 0, -1))
        self.assertEqual(summarize(samples), {
            "count": 21, "recovered": 20, "timeouts": 1,
            "median_ms": 10.5, "p95_ms": 19, "max_ms": 20,
        })

    def test_timeout_is_distinct_from_zero(self):
        self.assertIsNone(summarize([])["max_ms"])
        self.assertIsNone(summarize([None])["median_ms"])
        self.assertEqual(summarize([0.0, None])["p95_ms"], 0.0)

    def test_invalid_samples(self):
        for invalid in [-1, float("inf"), float("nan"), False]:
            with self.assertRaises(ValueError):
                summarize([invalid])
