"""A disposable Open vSwitch bridge and three independent Linux network stacks."""

import json
import secrets
import subprocess
import time


class LabError(RuntimeError):
    """Infrastructure failed, so no packet assertion can be trusted."""


def _run(*argv):
    try:
        return subprocess.run(
            argv, check=True, capture_output=True, text=True, timeout=6
        ).stdout.strip()
    except subprocess.CalledProcessError as exc:
        raise LabError(f"{' '.join(argv)}: {exc.stderr.strip() or exc.returncode}") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LabError(f"{' '.join(argv)}: {exc}") from exc


def _ovs(*args):
    return _run("ovs-vsctl", "--timeout=4", *args)


class Lab:
    """One private bridge per run. The caller owns all processes in its namespaces."""

    def __init__(self):
        prefix = "pp" + secrets.token_hex(4)
        self.bridge = prefix + "br"
        self.ip = {"uplink": "192.0.2.1", "host": "192.0.2.2", "guest": "192.0.2.3"}
        self.mac = {role: f"02:00:00:00:00:{n:02x}" for n, role in enumerate(self.ip, 1)}
        self.ns = {role: f"{prefix}-{role}" for role in self.ip}
        self.ports = {role: prefix + role[0] for role in self.ip}
        self._owned_ns = []
        self._owned_ports = []
        self._owns_bridge = False

    def _inventory(self):
        links = {link["ifname"] for link in json.loads(_run("ip", "-j", "link", "show"))}
        namespaces = {line.split()[0] for line in _run("ip", "netns", "list").splitlines()}
        bridges = set(_ovs("list-br").splitlines())
        return ((links & {*self.ports.values(), self.bridge})
                | (namespaces & set(self.ns.values())) | (bridges & {self.bridge}))

    def __enter__(self):
        if existing := self._inventory():
            raise LabError(f"Resource name collision: {sorted(existing)}")
        try:
            _ovs("add-br", self.bridge, "--", "set", "Bridge", self.bridge,
                 "fail_mode=secure", "datapath_type=system", "protocols=OpenFlow13")
            self._owns_bridge = True
            for role, ns in self.ns.items():
                _run("ip", "netns", "add", ns)
                self._owned_ns.append(ns)
                port = self.ports[role]
                _run("ip", "link", "add", port, "type", "veth", "peer", "name",
                     "eth0", "netns", ns)
                self._owned_ports.append(port)
                _run("ip", "link", "set", "dev", port, "up")
                ip = ("ip", "-n", ns)
                _run(*ip, "link", "set", "lo", "up")
                _run(*ip, "link", "set", "eth0", "address", self.mac[role], "up")
                _run(*ip, "addr", "add", self.ip[role] + "/24", "dev", "eth0")
                # No implicit layer-2 flood or ARP rule is needed in the test policy.
                for peer in self.ip:
                    if peer != role:
                        _run(*ip, "neigh", "replace", self.ip[peer], "lladdr",
                             self.mac[peer], "nud", "permanent", "dev", "eth0")
            expected = {"uplink": 1, "host": 2, "guest": 3}
            for role, number in expected.items():
                self._attach(self.ports[role], number)
            self._verify_mapping(expected)
            return self
        except BaseException:
            self.close()
            raise

    def _attach(self, port, number):
        _ovs("add-port", self.bridge, port, "--", "set", "Interface", port,
             f"ofport_request={number}")

    def mapping(self):
        """Read all three assignments in one OVSDB transaction."""
        queries = [arg for port in self.ports.values()
                   for arg in ("--", "get", "Interface", port, "ofport")]
        deadline = time.monotonic() + 3
        while True:
            raw = _ovs(*queries).splitlines()
            if len(raw) == len(self.ports) and all(value.isdigit() for value in raw):
                values = list(map(int, raw))
                if len(set(values)) == len(values) and min(values) > 0 and max(values) <= 65279:
                    return dict(zip(self.ports, values))
            if time.monotonic() >= deadline:
                raise LabError(f"Invalid or unavailable OpenFlow ports: {raw}")
            time.sleep(0.05)

    def _verify_mapping(self, expected):
        live = self.mapping()
        if live != expected:
            raise LabError(f"Requested OpenFlow ports {expected}, observed {live}")
        return live

    def renumber_guest(self):
        """Change the switch port while preserving the endpoint and its socket."""
        previous = self.mapping()
        target = 4 if previous["guest"] == 3 else 3
        if target in previous.values():
            raise LabError(f"Requested guest port {target} already assigned")
        port = self.ports["guest"]
        # Separate transactions are essential. OVS may coalesce a delete and
        # re-add sent in one transaction and leave the old port in place.
        _ovs("del-port", self.bridge, port)
        self._attach(port, target)
        return self._verify_mapping({**previous, "guest": target})

    def set_guest_up(self, up):
        port = self.ports["guest"]
        _run("ip", "link", "set", "dev", port, "up" if up else "down")
        deadline = time.monotonic() + 3
        while True:
            flags = json.loads(_run("ip", "-j", "link", "show", "dev", port))[0]["flags"]
            if ("UP" in flags) == up and ("LOWER_UP" in flags) == up:
                return
            if time.monotonic() >= deadline:
                raise LabError(f"Link transition failed on {port}: {flags}")
            time.sleep(0.05)

    def close(self):
        """Attempt every cleanup even if a prior command failed, then verify."""
        errors = []
        actions = []
        if self._owns_bridge:
            actions.append((_ovs, "--if-exists", "del-br", self.bridge))
        actions.extend((_run, "ip", "link", "del", "dev", p) for p in self._owned_ports)
        actions.extend((_run, "ip", "netns", "del", ns) for ns in self._owned_ns)
        for fn, *args in actions:
            try:
                fn(*args)
            except LabError as exc:
                errors.append(str(exc))
        self._owned_ports.clear()
        self._owned_ns.clear()
        self._owns_bridge = False
        if remaining := self._inventory():
            errors.append(f"remaining resources: {sorted(remaining)}")
        if errors:
            raise LabError("Cleanup failed: " + "; ".join(errors))

    def __exit__(self, exc_type, exc, tb):
        self.close()
