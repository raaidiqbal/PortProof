"""Unprivileged topology lifecycle tests. These never start an OVS process."""

import subprocess
import unittest
from unittest.mock import call, patch

from portproof.lab import Lab, LabError, _run


class LabTests(unittest.TestCase):
    def setUp(self):
        self.lab = Lab()
        runner = patch("portproof.lab._run", side_effect=self.respond)
        self.run_cmd = runner.start()
        self.addCleanup(runner.stop)
        self.assigned = "1\n2\n3"
        self.links = "[]"
        self.namespaces = ""

    def respond(self, *cmd):
        if cmd == ("ip", "-j", "link", "show"):
            return self.links
        if cmd == ("ip", "netns", "list"):
            return self.namespaces
        if cmd[-1] == "ofport":
            return self.assigned
        return ""

    def test_private_topology_and_static_neighbors(self):
        with self.lab as lab:
            self.assertEqual(lab.mapping(), {"uplink": 1, "host": 2, "guest": 3})
            self.run_cmd.assert_any_call(
                "ovs-vsctl", "--timeout=4", "add-br", lab.bridge, "--", "set",
                "Bridge", lab.bridge, "fail_mode=secure", "datapath_type=system",
                "protocols=OpenFlow13",
            )
            for role, ns in lab.ns.items():
                self.run_cmd.assert_any_call(
                    "ip", "link", "add", lab.ports[role], "type", "veth",
                    "peer", "name", "eth0", "netns", ns,
                )
                for peer in lab.ip.keys() - {role}:
                    self.run_cmd.assert_any_call(
                        "ip", "-n", ns, "neigh", "replace", lab.ip[peer],
                        "lladdr", lab.mac[peer], "nud", "permanent", "dev", "eth0",
                    )
        for ns in lab.ns.values():
            self.run_cmd.assert_any_call("ip", "netns", "del", ns)

    def test_existing_namespace_aborts_before_mutation(self):
        self.namespaces = self.lab.ns["host"] + " (id: 42)"
        with self.assertRaisesRegex(LabError, "collision"):
            with self.lab:
                self.fail("existing namespace accepted")
        self.assertEqual(self.run_cmd.call_count, 3)

    def test_partial_failure_cleans_only_created_resources(self):
        def reject_host(*cmd):
            if cmd == ("ip", "netns", "add", self.lab.ns["host"]):
                raise LabError("creation failed")
            return self.respond(*cmd)

        self.run_cmd.side_effect = reject_host
        with self.assertRaisesRegex(LabError, "creation failed"):
            with self.lab:
                self.fail("setup should fail")
        self.run_cmd.assert_any_call("ip", "netns", "del", self.lab.ns["uplink"])
        self.assertNotIn(call("ip", "netns", "del", self.lab.ns["host"]),
                         self.run_cmd.call_args_list)

    def test_interrupt_in_body_cleans_every_owned_resource(self):
        with self.assertRaises(KeyboardInterrupt):
            with self.lab as lab:
                raise KeyboardInterrupt
        self.run_cmd.assert_any_call("ovs-vsctl", "--timeout=4", "--if-exists",
                                     "del-br", lab.bridge)
        for port in lab.ports.values():
            self.run_cmd.assert_any_call("ip", "link", "del", "dev", port)
        for ns in lab.ns.values():
            self.run_cmd.assert_any_call("ip", "netns", "del", ns)

    def test_teardown_checks_actual_inventory(self):
        with self.assertRaisesRegex(LabError, "remaining resources"):
            with self.lab as lab:
                self.links = '[{"ifname":"' + lab.ports["guest"] + '"}]'

    def test_cleanup_failure_does_not_skip_later_steps(self):
        def reject_delete(*cmd):
            if "del-br" in cmd:
                raise LabError("daemon unavailable")
            return self.respond(*cmd)

        with self.assertRaisesRegex(LabError, "daemon unavailable"):
            with self.lab as lab:
                self.run_cmd.side_effect = reject_delete
        self.run_cmd.assert_any_call("ip", "netns", "del", lab.ns["guest"])

    def test_guest_recreated_in_two_transactions(self):
        with self.lab as lab:
            with patch.object(lab, "mapping", side_effect=[
                {"uplink": 1, "host": 2, "guest": 3},
                {"uplink": 1, "host": 2, "guest": 4},
            ]):
                self.assertEqual(lab.renumber_guest()["guest"], 4)
            port = lab.ports["guest"]
            self.run_cmd.assert_has_calls([
                call("ovs-vsctl", "--timeout=4", "del-port", lab.bridge, port),
                call("ovs-vsctl", "--timeout=4", "add-port", lab.bridge, port,
                     "--", "set", "Interface", port, "ofport_request=4"),
            ])

    def test_unchanged_port_is_infrastructure_failure(self):
        with self.lab as lab:
            with self.assertRaisesRegex(LabError, "observed"):
                lab.renumber_guest()

    def test_invalid_assignments_cannot_be_used_as_live_ports(self):
        for invalid in ("1\n2\n[]", "1\n2\n-1", "1\n2\n2", "1\n2\n0", "1\n2\n65535"):
            with self.subTest(value=invalid), patch("portproof.lab.time.monotonic",
                                                     side_effect=[0, 4]):
                self.assigned = invalid
                with self.assertRaisesRegex(LabError, "Invalid"):
                    self.lab.mapping()

    def test_link_waits_for_carrier(self):
        with self.lab as lab:
            with patch("portproof.lab._run", side_effect=[
                "", '[{"flags":["UP"]}]', '[{"flags":["UP","LOWER_UP"]}]'
            ]) as commands, patch("portproof.lab.time.sleep"):
                lab.set_guest_up(True)
                self.assertEqual(commands.call_count, 3)


class RunnerTests(unittest.TestCase):
    def test_timeout_is_a_lab_error(self):
        with patch("portproof.lab.subprocess.run",
                   side_effect=subprocess.TimeoutExpired("ip", 6)) as run:
            with self.assertRaisesRegex(LabError, "timed out"):
                _run("ip", "netns", "list")
        self.assertEqual(run.call_args.kwargs["timeout"], 6)
