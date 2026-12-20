"""Run probe processes only in the lab namespaces. Keep logs off blocking pipes."""
from contextlib import ExitStack
import json
from pathlib import Path
import secrets
import signal
import subprocess
import tempfile
import time

from .controller import PORT
from .lab import LabError

PROBE = Path(__file__).resolve().parents[1] / "build/probe"
INTERVAL_US = 10_000
# Index by stream rather than by flow cookie. The test contract is independent.
ROUTES = {1: ("uplink", "host"), 2: ("uplink", "guest"),
          3: ("host", "uplink"), 4: ("guest", "uplink"),
          5: ("host", "guest")}
DELIVER_TO = {1: "host", 2: "guest", 3: "uplink", 4: "uplink", 5: "drop"}


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


class Traffic(ExitStack):
    def __init__(self, lab, directory, count):
        super().__init__()
        self.lab, self.directory, self.count = lab, directory, count
        self.run = secrets.randbits(60) + 1
        self.receivers, self.senders = {}, {}
        self.capture = None

    def _spawn(self, role, *args, output=None):
        log = output or self.enter_context(tempfile.TemporaryFile())
        err = self.enter_context(tempfile.TemporaryFile())
        proc = subprocess.Popen(["ip", "netns", "exec", self.lab.ns[role],
                                 *map(str, args)], stdout=log, stderr=err)
        self.callback(stop, proc)
        return proc, log, err

    @staticmethod
    def _check(item, *, finished=False):
        proc, _, err = item
        result = proc.poll()
        if result != (0 if finished else None):
            err.seek(0)
            raise LabError(f"{proc.args[4]} unexpected exit {result}: {err.read()!r}")

    def _wait_ready(self, item, capture=False):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            self._check(item)
            # pread does not advance the shared child write position.
            import os
            head = os.pread(item[2 if capture else 1].fileno(), 1024, 0)
            if (b"listening on" if capture else b'{"event":"ready"}') in head:
                return
            time.sleep(0.005)
        raise LabError("Timed out waiting for capture or receiver readiness")

    def start(self, full, capture):
        if capture:
            pcap = self.enter_context((self.directory / "uplink.pcap").open("wb"))
            self.capture = self._spawn("uplink", "tcpdump", "-i", "eth0", "-U",
                                       "--immediate-mode", "-nn", "-s", 128,
                                       "-w", "-", "udp", "port", PORT, output=pcap)
            self._wait_ready(self.capture, True)
        for role in self.lab.ns:
            item = self._spawn(role, PROBE, "recv", self.lab.ip[role], PORT,
                               self.run, 30000)
            self.receivers[role] = item
            self._wait_ready(item)
        for stream in (ROUTES if full else (1, 2)):
            source, dest = ROUTES[stream]
            self.senders[stream] = self._spawn(
                source, PROBE, "send", self.lab.ip[source], self.lab.ip[dest],
                PORT, self.run, stream, self.count, INTERVAL_US)

    def finish(self):
        for item in self.senders.values():
            item[0].wait(timeout=self.count * INTERVAL_US / 1e6 + 2)
            self._check(item, finished=True)
        time.sleep(0.06)
        for item in self.receivers.values():
            self._check(item)
            stop(item[0])
            self._check(item, finished=True)
        if self.capture:
            self._check(self.capture)
            self.capture[0].send_signal(signal.SIGINT)
            self.capture[0].wait(timeout=3)
            self._check(self.capture, finished=True)
            if self.capture[1].tell() <= 24:
                raise LabError("Capture contains no packet records")
        tx, rx = [], []
        for group, rows in ((self.senders, tx), (self.receivers, rx)):
            for key, (_, log, _) in group.items():
                log.seek(0)
                role = ROUTES[key][0] if group is self.senders else key
                if group is self.receivers and json.loads(log.readline()) != {"event": "ready"}:
                    raise LabError("Missing ready marker")
                for line in log:
                    row = json.loads(line)
                    if group is self.senders and row.get("stream") != key:
                        raise LabError("Sender stream mismatch")
                    rows.append(dict(row, endpoint=role))
        with (self.directory / "events.ndjson").open("w") as file:
            for row in sorted(tx + rx, key=lambda x: x["ns"]):
                print(json.dumps(row, separators=(",", ":")), file=file)
        return tx, rx
