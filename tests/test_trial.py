"""Exercise the trial verdict with synthetic events and independent switch evidence."""
import unittest

from portproof.lab import LabError
from portproof.oracle import evaluate
from portproof.trial import assess


TICK = 500_000_000
START = 5 * TICK + TICK // 2
READY = 7 * TICK
DROP_TRACE = "Final flow: unchanged\nDatapath actions: drop"
FORWARD_TRACE = "Final flow: unchanged\nDatapath actions: 12"


def fixture(name="stale", *, count=18, missing=()):
    """Six pre-event sends, one during the change, then five seconds of probes.

    The guest fails from sequence 6 in stale mode. Corrected mode recovers at
    sequence 8. A smaller count shortens the post-event observation window.
    """
    full = name in ("baseline", "reconcile")
    stale = name == "stale"
    old = {"uplink": 1, "host": 2, "guest": 3}
    live = dict(old, guest=3 if full else 4)
    output = old["guest"] if stale else live["guest"]
    destinations = {1: "host", 2: "guest"}
    if full:
        destinations.update({3: "uplink", 4: "uplink", 5: "drop"})
    rules = {
        1: {"action": "output:2", "hits": count},
        2: {"action": f"output:{output}", "hits": count},
        5: {"action": "drop", "hits": count if full else 0},
    }
    tx, rx = [], []
    for stream, target in destinations.items():
        source = {3: "host", 4: "guest", 5: "host"}.get(stream, "uplink")
        for seq in range(count):
            sent = seq * TICK
            fields = dict(run=42, stream=stream, seq=seq, sent_ns=sent)
            tx.append(dict(fields, ns=sent + 1, endpoint=source, event="sent"))
            if target == "drop" or (stream, seq) in missing:
                continue
            if stream == 2 and not full and seq >= 6 and (stale or seq < 8):
                continue
            rx.append(dict(fields, ns=sent + 1000, endpoint=target, event="received"))
    ready = None if full else READY
    evidence = evaluate(tx, rx, destinations, count, 42, ready_ns=ready)
    return dict(name=name, evidence=evidence, tx=tx, rx=rx, start=None if full else START,
                ready=ready, old=old, live=live, rules=rules,
                trace=DROP_TRACE if stale else FORWARD_TRACE)


class StaleTrialTests(unittest.TestCase):
    def test_expected_failure_requires_missing_port_and_observed_drop(self):
        result = assess(**fixture())
        self.assertEqual(result["status"], "pass")
        self.assertTrue(result["expected_fault"])
        self.assertEqual(result["delivery"]["status"], "fail")
        self.assertEqual(result["ready_seq"], 7)
        self.assertEqual(result["guest_seqs"], list(range(6)))
        self.assertEqual(result["host_seqs"], list(range(18)))
        self.assertEqual(result["guest_hits"], 18)

    def test_counters_alone_do_not_prove_drop(self):
        for trace in ("", FORWARD_TRACE):
            with self.subTest(trace=trace):
                case = fixture()
                case["trace"] = trace
                self.assertEqual(assess(**case)["status"], "fail")

    def test_drop_trace_alone_does_not_prove_hits(self):
        case = fixture()
        case["rules"][2]["hits"] = 17  # One fewer than the total emitted.
        self.assertEqual(assess(**case)["status"], "fail")

    def test_unrelated_missing_port_is_not_the_expected_fault(self):
        case = fixture()
        case["rules"][2]["action"] = "output:99"
        self.assertEqual(assess(**case)["status"], "fail")

    def test_reused_old_port_is_not_a_missing_port(self):
        case = fixture()
        case["live"]["host"] = case["old"]["guest"]
        self.assertEqual(assess(**case)["status"], "fail")

    def test_healthy_delivery_cannot_be_accepted_as_fault_detection(self):
        case = fixture("repaired")
        case["name"] = "stale"
        case["rules"][2]["action"] = "output:3"
        case["trace"] = DROP_TRACE
        self.assertEqual(case["evidence"]["status"], "pass")
        self.assertEqual(assess(**case)["status"], "fail")

    def test_short_window_is_infrastructure_error(self):
        case = fixture(count=17)
        self.assertEqual(case["evidence"]["status"], "fail")
        with self.assertRaisesRegex(LabError, "deadline"):
            assess(**case)

    def test_no_port_change_invalidates_trial(self):
        case = fixture()
        case["live"] = case["old"]
        with self.assertRaisesRegex(LabError, "Port never moved"):
            assess(**case)

    def test_inconclusive_evidence_cannot_confirm_expected_failure(self):
        case = fixture(count=16)
        self.assertEqual(case["evidence"]["status"], "inconclusive")
        with self.assertRaises(LabError):
            assess(**case)

    def test_host_control_loss_invalidates_negative_control(self):
        result = assess(**fixture(missing={(1, 12)}))
        self.assertEqual(result["status"], "fail")
        self.assertIn("Host control failed", result["errors"])


class PositiveTrialTests(unittest.TestCase):
    def test_repaired_guest_stays_healthy_after_recovery(self):
        result = assess(**fixture("repaired"))
        self.assertEqual(result["status"], "pass")
        self.assertFalse(result["expected_fault"])
        self.assertAlmostEqual(result["recovery_ms"], 500.001)

    def test_repaired_guest_does_not_recover(self):
        case = fixture()
        case["name"] = "repaired"
        case["rules"][2]["action"] = "output:4"
        case["trace"] = FORWARD_TRACE
        self.assertEqual(assess(**case)["status"], "fail")

    def test_observed_drop_disagrees_with_successful_recovery(self):
        case = fixture("repaired")
        case["trace"] = DROP_TRACE
        self.assertEqual(assess(**case)["status"], "fail")

    def test_missing_trace_cannot_substantiate_repair(self):
        case = fixture("repaired")
        case["trace"] = ""
        self.assertEqual(assess(**case)["status"], "fail")

    def test_preexisting_guest_loss_is_not_part_of_the_transition(self):
        for name in ("stale", "repaired"):
            with self.subTest(name=name):
                case = fixture(name, missing={(2, 1)})
                result = assess(**case)
                self.assertEqual(result["status"], "fail")
                self.assertIn("Guest traffic already failed before transition", result["errors"])

    def test_explicit_deny_requires_exact_counter_and_drop_action(self):
        for name in ("baseline", "reconcile"):
            with self.subTest(name=name):
                self.assertEqual(assess(**fixture(name))["status"], "pass")
            for hits, action in [(17, "drop"), (19, "drop"), (18, "output:3")]:
                with self.subTest(name=name, hits=hits, action=action):
                    case = fixture(name)
                    case["rules"][5] = {"hits": hits, "action": action}
                    self.assertEqual(assess(**case)["status"], "fail")
