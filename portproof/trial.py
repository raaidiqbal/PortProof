"""A measured workload, a bounded event window and an independent verdict."""
import json
import re
import time

from .controller import Controller, snapshot
from .lab import LabError
from .oracle import evaluate
from .traffic import DELIVER_TO, Traffic


def assess(name, evidence, tx, rx, start, ready, old, live, rules, trace):
    """The negative control must fail for exactly the predicted reason."""
    if evidence["status"] == "inconclusive":
        raise LabError(str(evidence["errors"]))
    errors = []
    guest = evidence["streams"]["2"]
    sent = sorted((e for e in tx if e["stream"] == 2), key=lambda x: x["seq"])
    count = len(sent)
    host_seqs, guest_seqs = (
        sorted(e["seq"] for e in rx if e["stream"] == i) for i in (1, 2))
    action = rules[2]["action"]
    if not action.startswith("output:"):
        raise LabError(f"Invalid guest action {action}")
    output = int(action.split(":")[1])
    hit_count = rules[2]["hits"]
    first = None
    if ready is not None:
        prior = [e["seq"] for e in sent if e["ns"] < start]
        if len(prior) < 5:
            raise LabError("Too few probes before transition")
        if not set(prior[:-1]).issubset(guest_seqs):
            errors.append("Guest traffic already failed before transition")
        first = next(e["seq"] for e in sent if e["sent_ns"] >= ready)
        if name != "link" and live["guest"] == old["guest"]:
            raise LabError("Port never moved")
        if name == "link" and guest["lost"] == 0:
            errors.append("Link interruption did not affect any probe")

    if name == "stale":
        if evidence["status"] != "fail" or guest["recovery_ms"] is not None:
            errors.append("Negative control did not fail the recovery check")
        if guest["duplicates"] or guest["misdirected"] or any(i >= first for i in guest_seqs):
            errors.append("Unexpected guest delivery signature")
        if host_seqs != list(range(count)) or evidence["streams"]["1"]["misdirected"]:
            errors.append("Host control failed")
        if output != old["guest"] or output in live.values():
            errors.append("Programmed output is not the missing port")
        if hit_count != count or "Datapath actions: drop" not in trace:
            errors.append("Missing switch evidence for silent drop")
        if sent[-1]["sent_ns"] - ready < 5_000_000_000:
            raise LabError("Stale case did not observe the full five-second deadline")
    else:
        errors.extend(evidence["errors"])
        if output != live["guest"] or not re.search(r"^Datapath actions: [0-9]+$", trace, re.M):
            errors.append("Observed guest path disagrees with the live mapping")
    if name in ("baseline", "reconcile"):
        if rules[5]["hits"] != count or rules[5]["action"] != "drop":
            errors.append("Expected explicit deny counter was not observed")
    return dict(name=name, status="fail" if errors else "pass", errors=errors,
                expected_fault=name == "stale", mapping_before=old, mapping_after=live,
                output=output, guest_hits=hit_count, count=count, guest_seqs=guest_seqs,
                host_seqs=host_seqs, ready_seq=first, recovery_ms=guest["recovery_ms"],
                transition_ns=start, ready_ns=ready, delivery=evidence, rules=rules)


def execute(lab, directory, name):
    directory.mkdir()
    full = name in ("baseline", "reconcile")
    fast = name.startswith("cycle-")
    count = 60 if full else (85 if fast else 600)
    old = lab.mapping()
    ctl = Controller(lab)
    ctl.apply()
    before = ctl.dump()
    (directory / "before.txt").write_text(before + "\n")
    start = ready = None
    with Traffic(lab, directory, count) as traffic:
        traffic.start(full, capture=not fast)
        time.sleep(0.15)
        if name == "reconcile":
            for _ in range(3):
                ctl.apply()
        elif not full:
            start = time.monotonic_ns()
            if name == "link":
                lab.set_guest_up(False)
                time.sleep(0.10)
                lab.set_guest_up(True)
            else:
                lab.renumber_guest()
            ready = time.monotonic_ns()
            if name == "restart":
                ctl = Controller(lab, saved=old)
            ctl.apply(inject_stale=name == "stale")
        tx, rx = traffic.finish()
        contract = {i: DELIVER_TO[i] for i in traffic.senders}
        evidence = evaluate(tx, rx, contract, count, traffic.run, ready,
                            budget_ms=300 if fast else 5000)
    live = lab.mapping()
    # OVS can aggregate datapath counters lazily. Poll until the control and
    # unchanged test rules have accounted for the observed workload.
    deadline = time.monotonic() + 3
    while True:
        after = ctl.dump()
        rules = snapshot(after)
        if (rules[1]["hits"] >= count and
                (not full or rules[5]["hits"] >= count) and
                (name != "stale" or rules[2]["hits"] >= count)):
            break
        if time.monotonic() > deadline:
            raise LabError("Switch counters did not settle: " + after)
        time.sleep(0.05)
    trace = ctl.trace()
    (directory / "after.txt").write_text(after + "\n")
    (directory / "trace.txt").write_text(trace + "\n")
    result = assess(name, evidence, tx, rx, start, ready, old, live, rules, trace)
    result.update(run=traffic.run, bridge=lab.bridge, budget_ms=300 if fast else 5000)
    (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
