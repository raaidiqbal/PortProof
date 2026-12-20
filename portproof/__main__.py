"""PortProof command line and portable test evidence."""
import argparse
import datetime as dt
import json
import os
import platform
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import xml.etree.ElementTree as ET

from .lab import Lab, LabError, _run
from .oracle import summarize
from .traffic import INTERVAL_US, PROBE
from .trial import execute
from .view import render


def environment():
    if platform.system() != "Linux" or os.geteuid():
        raise LabError("Use Linux with root privileges for namespace integration tests")
    for binary in ("ovs-vsctl", "ovs-ofctl", "ovs-appctl", "ip", "tcpdump"):
        if not shutil.which(binary):
            raise LabError(f"Missing dependency: {binary}")
    if not os.access(PROBE, os.X_OK):
        raise LabError("Build the C++ probes with make build/probe first")
    _run("ovs-vsctl", "--timeout=4", "list-br")
    env = dict(kernel=platform.release(), ovs=_run("ovs-ofctl", "--version").splitlines()[0],
               python=platform.python_version(), interval_us=INTERVAL_US, streak=10)
    try:
        env["commit"] = _run("git", "rev-parse", "HEAD")
    except LabError:
        env["commit"] = "unavailable"
    return env


def write_report(path, report):
    results = report["trials"]
    samples = [t["recovery_ms"] for t in results
               if t["ready_seq"] is not None and not t["expected_fault"]]
    report["summary"] = summarize(samples)
    report["deadline_misses"] = sum(
        t["recovery_ms"] is None or t["recovery_ms"] > t["budget_ms"] for t in results
        if t["ready_seq"] is not None and not t["expected_fault"])
    failures = [t for t in results if t["status"] != "pass"]
    suite = ET.Element("testsuite", name=report["mode"], tests=str(len(results)),
                       failures=str(len(failures)))
    lines = ["# PortProof · " + report["mode"], "",
             "Measured on Linux OVS. The stale trial passes only on verified fault detection.",
             "", "| Trial | Verdict | Guest port | Output | Guest received | Host received | Recovery (ms) |",
             "|---|---|---:|---:|---:|---:|---:|"]
    for t in results:
        case = ET.SubElement(suite, "testcase", name=t["name"], classname="portproof")
        if t["errors"]:
            ET.SubElement(case, "failure").text = "\n".join(t["errors"])
        ms = "—" if t["recovery_ms"] is None else f"{t['recovery_ms']:.3f}"
        lines.append(f"| {t['name']} | {t['status']} | {t['mapping_after']['guest']} | "
                     f"{t['output']} | {len(t['guest_seqs'])}/{t['count']} | "
                     f"{len(t['host_seqs'])}/{t['count']} | {ms} |")
    ET.ElementTree(suite).write(path / "junit.xml", encoding="utf-8", xml_declaration=True)
    (path / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (path / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    (path / "index.html").write_text(render(report), encoding="utf-8")
    return len(failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("demo", "regression", "campaign", "doctor"))
    parser.add_argument("--cycles", type=int, default=100)
    parser.add_argument("--out", type=Path, default=Path("reports"))
    args = parser.parse_args()
    if not 1 <= args.cycles <= 1000:
        parser.error("cycles must be between 1 and 1000")
    os.environ["LC_ALL"] = "C"
    env = environment()
    print(env, flush=True)
    if args.mode == "doctor":
        with Lab() as lab:
            print("Private topology ready", lab.mapping())
        print("Cleanup verified.")
        return 0
    names = {"demo": ["baseline", "stale", "repaired"],
             "regression": ["baseline", "repaired", "reconcile", "link", "restart"],
             "campaign": [f"cycle-{i+1:03d}" for i in range(args.cycles)]}[args.mode]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = args.out / f"{args.mode}-{stamp}"
    path.mkdir(parents=True)
    print(f"Evidence: {path}", flush=True)
    report = dict(mode=args.mode, started=stamp, environment=env, trials=[])
    try:
        for name in names:
            with Lab() as lab:
                trial = execute(lab, path / name, name)
            report["trials"].append(trial)
            print(f"{name:12s} {trial['status']:4s}   guest {len(trial['guest_seqs'])}/"
                  f"{trial['count']}   recovery ms {trial['recovery_ms']}  "
                  f"{' '.join(trial['errors'])}", flush=True)
        failed = write_report(path, report)
        print(report["summary"])
        return int(bool(failed))
    except BaseException as exc:
        (path / "INCOMPLETE.txt").write_text(f"{type(exc).__name__}: {exc}\n")
        raise


def interrupt(signum, frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    try:
        sys.exit(main())
    except (LabError, OSError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        sys.exit(f"PortProof incomplete: {exc or 'interrupted'}")
