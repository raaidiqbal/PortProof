"""Exercise the controller without Linux privileges or a running switch."""

import unittest
from unittest.mock import Mock, patch

from portproof.controller import Controller, policy, snapshot
from portproof.lab import LabError


IP = {"uplink": "192.0.2.1", "host": "192.0.2.2", "guest": "192.0.2.3"}
ORIGINAL = {"uplink": 1, "host": 2, "guest": 3}
LIVE = {**ORIGINAL, "guest": 4}

# Deliberately out of cookie order. Keep this fixture independent of policy().
DUMP = """OFPST_FLOW reply (OF1.3) (xid=0x2):
 cookie=0x4, duration=2.3s, table=0, n_packets=7, n_bytes=700, priority=100,udp,in_port=4 actions=output:1
 cookie=0x1, duration=2.3s, table=0, n_packets=24, n_bytes=2400, priority=100,udp,in_port=1 actions=output:2
 cookie=0x2, duration=2.3s, table=0, n_packets=21, n_bytes=2100, priority=100,udp,in_port=1 actions=output:4
 cookie=0x3, duration=2.3s, table=0, n_packets=5, n_bytes=500, priority=100,udp,in_port=2 actions=output:1
 cookie=0x5, duration=2.3s, table=0, n_packets=0, n_bytes=0, priority=100,udp,in_port=2 actions=drop
 cookie=0x6, duration=2.3s, table=0, n_packets=8, n_bytes=800, priority=0 actions=drop
"""


class PolicyTests(unittest.TestCase):
    def test_all_paths_and_default_drop(self):
        rules = policy(IP, LIVE)
        # Check the match fields as well as the output port. A functioning
        # forward path alone would miss a stale guest ingress port.
        expected = [
            (1, 1, "192.0.2.1", "192.0.2.2", "output:2"),
            (2, 1, "192.0.2.1", "192.0.2.3", "output:4"),
            (3, 2, "192.0.2.2", "192.0.2.1", "output:1"),
            (4, 4, "192.0.2.3", "192.0.2.1", "output:1"),
            (5, 2, "192.0.2.2", "192.0.2.3", "drop"),
        ]
        self.assertCountEqual(rules, [
            f"cookie=0x{cookie},priority=100,in_port={port},udp,nw_src={src},"
            f"nw_dst={dst},tp_dst=45123,actions={action}"
            for cookie, port, src, dst, action in expected
        ] + ["cookie=0x6,priority=0,actions=drop"])

    def test_snapshot_preserves_counts_by_cookie(self):
        self.assertEqual(snapshot(DUMP), {
            1: {"hits": 24, "action": "output:2"},
            2: {"hits": 21, "action": "output:4"},
            3: {"hits": 5, "action": "output:1"},
            4: {"hits": 7, "action": "output:1"},
            5: {"hits": 0, "action": "drop"},
            6: {"hits": 8, "action": "drop"},
        })

    def test_incomplete_unexpected_or_malformed_dump_cannot_pass(self):
        for bad in ("", DUMP.rsplit(" cookie=", 1)[0],
                    DUMP.replace("0x6", "0xa"), DUMP + DUMP.splitlines()[1],
                    DUMP.replace("n_packets=21", "n_packets=unknown")):
            with self.subTest(dump=bad), self.assertRaises(LabError):
                snapshot(bad)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.lab = Mock(bridge="pp-test", ip=IP)
        self.lab.mapping.return_value = LIVE
        self.controller = Controller(self.lab, saved=ORIGINAL.copy())
        run = patch("portproof.controller.subprocess.run")
        self.run = run.start()
        self.addCleanup(run.stop)
        self.run.return_value.returncode = 0

    def test_injection_reuses_cached_mapping_then_rediscovery_repairs_it(self):
        self.controller.apply(inject_stale=True)
        self.lab.mapping.assert_not_called()
        faulty = self.run.call_args.kwargs["input"].splitlines()
        self.assertIn("actions=output:3", faulty[1])
        self.controller.apply()
        self.lab.mapping.assert_called_once_with()
        repaired = self.run.call_args.kwargs["input"].splitlines()
        self.assertIn("actions=output:4", repaired[1])
        self.assertIn("in_port=4,", repaired[3])
        self.assertEqual([i for i, pair in enumerate(zip(faulty, repaired))
                          if pair[0] != pair[1]], [1, 3])
        self.assertEqual(self.controller.cache, LIVE)

    def test_repeated_apply_refreshes_live_ports_and_replaces_policy_atomically(self):
        self.controller.apply()
        self.controller.apply()
        self.assertEqual(self.lab.mapping.call_count, 2)
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(*self.run.call_args_list)
        self.assertEqual(self.run.call_args.args[0], [
            "ovs-ofctl", "-O", "OpenFlow13", "--bundle", "replace-flows", "pp-test", "-"
        ])

    def test_injection_requires_a_cache(self):
        with self.assertRaisesRegex(LabError, "No cached assignment"):
            Controller(self.lab).apply(inject_stale=True)
        self.run.assert_not_called()

    def test_mapping_error_never_falls_back_to_stale_data(self):
        self.lab.mapping.side_effect = LabError("unavailable")
        with self.assertRaisesRegex(LabError, "unavailable"):
            self.controller.apply()
        self.run.assert_not_called()

    def test_rejected_transaction_is_an_infrastructure_error(self):
        self.run.return_value.returncode = 1
        self.run.return_value.stderr = "bundle rejected\n"
        with self.assertRaisesRegex(LabError, "bundle rejected"):
            self.controller.apply()

    @patch("portproof.controller._run", return_value=DUMP)
    def test_dump_requests_numeric_port_ids(self, command):
        self.assertEqual(snapshot(self.controller.dump())[2]["action"], "output:4")
        command.assert_called_once_with(
            "ovs-ofctl", "-O", "OpenFlow13", "--no-names", "dump-flows", "pp-test"
        )

    @patch("portproof.controller._run", return_value="trace output")
    def test_trace_uses_live_uplink(self, command):
        self.lab.mapping.return_value = {**LIVE, "uplink": 9}
        self.assertEqual(self.controller.trace(), "trace output")
        command.assert_called_once_with(
            "ovs-appctl", "ofproto/trace", "pp-test",
            "in_port=9,udp,nw_src=192.0.2.1,nw_dst=192.0.2.3,udp_dst=45123",
        )
