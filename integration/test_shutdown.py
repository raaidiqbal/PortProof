"""These tests create real temporary network resources. Run via make shutdown-test."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from portproof.controller import Controller
from portproof.lab import Lab, LabError
from portproof.traffic import Traffic, stop


class ShutdownTests(unittest.TestCase):
    def test_receiver_failure_invalidates_run(self):
        with TemporaryDirectory() as tmp, Lab() as lab:
            Controller(lab).apply()
            with Traffic(lab, Path(tmp), 25) as traffic:
                traffic.start(full=False, capture=False)
                stop(traffic.receivers["guest"][0])
                with self.assertRaisesRegex(LabError, "unexpected exit"):
                    traffic.finish()
            for item in [*traffic.senders.values(), *traffic.receivers.values()]:
                self.assertIsNotNone(item[0].poll())
        self.assertEqual(lab._inventory(), set())

    def test_interrupted_run_has_no_orphans(self):
        with TemporaryDirectory() as tmp, self.assertRaises(KeyboardInterrupt), Lab() as lab:
            Controller(lab).apply()
            with Traffic(lab, Path(tmp), 100) as traffic:
                traffic.start(full=False, capture=True)
                raise KeyboardInterrupt
        for item in [*traffic.senders.values(), *traffic.receivers.values(), traffic.capture]:
            self.assertIsNotNone(item[0].poll())
        self.assertEqual(lab._inventory(), set())
