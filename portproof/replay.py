"""Recompute verdicts offline from saved evidence, even without a Linux host."""
import argparse
import json
from pathlib import Path

from .controller import snapshot
from .oracle import evaluate, summarize
from .traffic import DELIVER_TO
from .trial import assess


def replay(directory: Path):
    saved = json.loads((directory / "results.json").read_text(encoding="utf-8"))
    names = [t["name"] for t in saved["trials"]]
    if not names or len(names) != len(set(names)):
        raise ValueError("Empty or repeated trial")
    samples = []
    for trial in saved["trials"]:
        name = trial["name"]
        if Path(name).name != name or name in (".", ".."):
            raise ValueError("Invalid trial name")
        base = directory / name
        if json.loads((base / "result.json").read_text()) != trial:
            raise ValueError(f"{name}: mismatched ledger")
        events = [json.loads(line) for line in (base / "events.ndjson").read_text().splitlines()]
        tx = [e for e in events if e["event"] == "sent"]
        rx = [e for e in events if e["event"] == "received"]
        if len(tx) + len(rx) != len(events):
            raise ValueError(f"{name}: unknown log event")
        full = name in ("baseline", "reconcile")
        contract = DELIVER_TO if full else {i: DELIVER_TO[i] for i in (1, 2)}
        evidence = evaluate(tx, rx, contract, trial["count"], trial["run"],
                            trial["ready_ns"], trial["budget_ms"])
        check = assess(name, evidence, tx, rx, trial["transition_ns"], trial["ready_ns"],
                       trial["mapping_before"], trial["mapping_after"],
                       snapshot((base / "after.txt").read_text()), (base / "trace.txt").read_text())
        # JSON converts integer rule numbers into string keys.
        for key, value in json.loads(json.dumps(check)).items():
            if trial[key] != value:
                raise ValueError(f"{name}: could not reproduce {key}")
        if check["status"] != "pass":
            raise ValueError(f"{name}: failed checks {check['errors']}")
        if check["ready_seq"] is not None and not check["expected_fault"]:
            samples.append(check["recovery_ms"])
    if summarize(samples) != saved["summary"]:
        raise ValueError("Summary disagrees with observations")
    return len(names)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", type=Path, nargs="+")
    for directory in parser.parse_args().directories:
        print(f"{directory}: {replay(directory)} verified")
