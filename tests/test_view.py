"""Contract tests for the offline evidence document."""

import unittest

from portproof.view import render


def trial(**kwargs):
    return {
        "name": "stale", "status": "pass", "expected_fault": True,
        "mapping_before": {"guest": 3}, "mapping_after": {"guest": 4},
        "output": 3, "guest_hits": 5, "count": 5,
        "guest_seqs": [0, 1], "host_seqs": list(range(5)),
        "ready_seq": 2, "recovery_ms": None, "errors": [],
        **kwargs,
    }


def report(*trials):
    return {
        "mode": "demo",
        "environment": {"kernel": "Linux", "ovs": "Open vSwitch"},
        "trials": trials,
        "summary": {"count": 0, "median_ms": None, "p95_ms": None,
                    "max_ms": None, "timeouts": 0},
    }


class ViewTests(unittest.TestCase):
    def test_expected_failure_and_observed_sequences(self):
        page = render(report(trial(guest_seqs=[0, 0, 1])))
        self.assertIn("Guest delivery, 3 missing", page)
        self.assertIn("Host delivery, 0 missing", page)
        self.assertIn("0/3 delivered from #2", page)
        self.assertIn("Fault detected", page)
        self.assertIn("All checks passed", page)
        self.assertNotIn("0.000</dd>", page)

    def test_failed_detection_is_not_a_success(self):
        page = render(report(trial(status="fail", errors=["no usable evidence"])))
        self.assertIn("Review failed checks", page)
        self.assertIn("no usable evidence", page)
        self.assertNotIn("Fault detected", page)
        self.assertNotIn("The injected fault was detected", page)

    def test_untrusted_text_is_escaped(self):
        payload = '<script src="oops"></script>'
        data = report(trial(name=payload, errors=[payload], output=payload))
        data["mode"] = data["environment"]["kernel"] = payload
        page = render(data)
        self.assertNotIn("<script", page)
        self.assertIn("&lt;script src=&quot;oops&quot;&gt;", page)

    def test_campaign_limits_charts_and_shows_all_rows(self):
        data = report(*(trial(name=f"cycle-{i}", expected_fault=False, output=4,
                              recovery_ms=i/10) for i in range(100)))
        data["mode"] = "campaign"
        data["trials"][42]["status"] = "fail"
        page = render(data)
        self.assertEqual(page.count("<article>"), 3)
        self.assertIn("<h3>cycle-42</h3>", page)
        self.assertIn("<td>cycle-81</td>", page)
        self.assertIn("<td>8.100</td>", page)
        self.assertEqual(page.count("<td>cycle-"), 100)

    def test_empty_run_cannot_claim_success(self):
        page = render(report())
        self.assertIn("No trials recorded", page)
        self.assertNotIn("All checks passed", page)


if __name__ == "__main__":
    unittest.main()
