"""Exercise the compiled probes on Linux loopback without root privileges."""

import json
import select
import socket
import struct
import subprocess
import sys
import time
import unittest
from pathlib import Path

PROBE = Path(__file__).resolve().parents[1] / "build" / "probe"
IP = "127.0.0.1"
RUN = 2**63 + 42


def invoke(*args):
    return subprocess.run(
        [PROBE, *map(str, args)], capture_output=True, text=True, timeout=3
    )


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux socket probes")
class ProbeTests(unittest.TestCase):
    def receiver(self, timeout_ms=5000):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reservation:
            reservation.bind((IP, 0))
            port = reservation.getsockname()[1]
        proc = subprocess.Popen(
            [PROBE, "recv", IP, str(port), str(RUN), str(timeout_ms)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        def cleanup():
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)
            proc.stdout.close()
            proc.stderr.close()

        self.addCleanup(cleanup)
        self.assertTrue(select.select([proc.stdout], [], [], 2)[0], "no ready event")
        self.assertEqual(json.loads(proc.stdout.readline()), {"event": "ready"})
        return proc, port

    def read_event(self, proc):
        # A missing packet must fail the test instead of hanging the suite.
        line = proc.stdout.readline()
        self.assertTrue(line, "receiver exited without reporting the expected packet")
        return json.loads(line)

    def stop_receiver(self, proc):
        proc.terminate()
        self.assertEqual(proc.wait(timeout=2), 0)
        self.assertEqual(proc.stderr.read(), "")
        self.assertEqual(proc.stdout.read(), "")

    def test_loopback_preserves_sequence_and_send_time(self):
        proc, port = self.receiver()
        sender = invoke("send", IP, IP, port, RUN, 9, 5, 2000)
        self.assertEqual(sender.returncode, 0, sender.stderr)
        sent = [json.loads(line) for line in sender.stdout.splitlines()]
        self.assertEqual(len(sent), 5)
        for seq, tx in enumerate(sent):
            rx = self.read_event(proc)
            self.assertEqual(tx["event"], "sent")
            self.assertEqual(rx["event"], "received")
            for record in (tx, rx):
                self.assertEqual((record["run"], record["stream"], record["seq"]), (RUN, 9, seq))
                self.assertLessEqual(record["sent_ns"], record["ns"])
            self.assertEqual(tx["sent_ns"], rx["sent_ns"])
        self.stop_receiver(proc)

    def test_wire_format_and_invalid_datagrams(self):
        proc, port = self.receiver()
        sent = time.monotonic_ns()
        valid = struct.pack("!5Q", 0x5050524F42450001, RUN, 3, 17, sent)
        other = struct.pack("!5Q", 0x5050524F42450001, RUN - 1, 3, 17, sent)
        final = struct.pack("!5Q", 0x5050524F42450001, RUN, 3, 18, sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for data in (b"", valid[:-1], valid + b"x", bytes(40), other, valid, valid, final):
                sock.sendto(data, (IP, port))
        # Duplicates must remain observable to the independent verifier.
        for seq in (17, 17, 18):
            rx = self.read_event(proc)
            self.assertEqual(rx["sent_ns"], sent)
            self.assertEqual((rx["stream"], rx["run"], rx["seq"]), (3, RUN, seq))
        self.stop_receiver(proc)

    def test_idle_timeout(self):
        proc, _ = self.receiver(timeout_ms=100)
        self.assertEqual(proc.wait(timeout=2), 0)
        self.assertEqual(proc.stdout.read(), "")

    def test_bind_failure_never_signals_readiness(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((IP, 0))
            failed = invoke("recv", IP, sock.getsockname()[1], RUN, 100)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("bind", failed.stderr)
        self.assertEqual(failed.stdout, "")

    def test_invalid_arguments(self):
        for args in (
            (),
            ("recv", "invalid", 5555, RUN, 10),
            ("recv", IP, 65536, RUN, 10),
            ("recv", IP, 5555, 0, 10),
            ("recv", IP, 5555, RUN, 0),
            ("send", IP, IP, 5555, RUN, 0, 1, 0),
            ("send", IP, IP, 5555, RUN, 1, -1, 0),
            ("send", IP, IP, 5555, RUN, 1, "1x", 0),
            ("send", IP, IP, 5555, 2**64, 1, 1, 0),
        ):
            with self.subTest(args=args):
                failed = invoke(*args)
                self.assertNotEqual(failed.returncode, 0)
                self.assertTrue(failed.stderr)
                self.assertEqual(failed.stdout, "")


if __name__ == "__main__":
    unittest.main()
