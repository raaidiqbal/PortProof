"""Small OpenFlow controller. Only the disposable PortProof bridge is managed."""
import re
import subprocess

from .lab import LabError, _run

PORT = 45123


def policy(ip, ports):
    """Route three interfaces by IPv4 destination. Never flood."""
    paths = [("uplink", "host"), ("uplink", "guest"), ("host", "uplink"),
             ("guest", "uplink"), ("host", "guest")]
    rows = []
    for cookie, (src, dst) in enumerate(paths, start=1):
        action = "drop" if cookie == 5 else f"output:{ports[dst]}"
        rows.append(f"cookie=0x{cookie:x},priority=100,in_port={ports[src]},"
                    f"udp,nw_src={ip[src]},nw_dst={ip[dst]},tp_dst={PORT},actions={action}")
    return rows + ["cookie=0x6,priority=0,actions=drop"]


def snapshot(text):
    """Require exactly one rule per cookie in an observed OVS flow dump."""
    rules = {}
    for line in text.splitlines():
        if "cookie=" not in line:
            continue
        match = re.search(r"cookie=0x([a-f0-9]+).*?n_packets=(\d+).*?actions=(\S+)", line)
        if not match:
            raise LabError("Unrecognized OVS rule: " + line)
        cookie, hits, action = match.groups()
        number = int(cookie, 16)
        if number in rules:
            raise LabError(f"Repeated cookie {cookie}")
        rules[number] = {"hits": int(hits), "action": action}
    if set(rules) != set(range(1, 7)):
        raise LabError("Incomplete or unexpected policy")
    return rules


class Controller:
    def __init__(self, lab, saved=None):
        self.lab = lab
        self.cache = saved

    def apply(self, *, inject_stale=False):
        # The deliberate regression skips rediscovery of the output port.
        if not inject_stale:
            self.cache = self.lab.mapping()
        if self.cache is None:
            raise LabError("No cached assignment available for fault injection")
        flows = policy(self.lab.ip, self.cache)
        result = subprocess.run(
            ["ovs-ofctl", "-O", "OpenFlow13", "--bundle", "replace-flows",
             self.lab.bridge, "-"], input="\n".join(flows) + "\n",
            timeout=5, text=True, capture_output=True)
        if result.returncode:
            raise LabError(result.stderr.strip() or "Flow installation failed")

    def dump(self):
        return _run("ovs-ofctl", "-O", "OpenFlow13", "--no-names",
                    "dump-flows", self.lab.bridge)

    def trace(self):
        live = self.lab.mapping()
        flow = (f"in_port={live['uplink']},udp,nw_src={self.lab.ip['uplink']},"
                f"nw_dst={self.lab.ip['guest']},udp_dst={PORT}")
        return _run("ovs-appctl", "ofproto/trace", self.lab.bridge, flow)
