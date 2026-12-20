"""Decide delivery from probe evidence, independently of the switch and controller."""

from collections import Counter
from math import ceil, isfinite
from statistics import median


ENDPOINTS = ("host", "guest", "uplink")
NS_PER_MS = 1_000_000


def summarize(samples_ms: list[float | None]) -> dict:
    """Summarize observed recoveries in ms. None means a timeout, never zero."""
    values = [value for value in samples_ms if value is not None]
    if any(type(v) not in (int, float) or not isfinite(v) or v < 0 for v in values):
        raise ValueError("recovery samples must be finite nonnegative numbers or None")
    values.sort()
    n = len(values)
    return {
        "count": len(samples_ms),
        "recovered": n,
        "timeouts": len(samples_ms) - n,
        "median_ms": median(values) if n else None,
        "p95_ms": values[ceil(0.95 * n) - 1] if n else None,
        "max_ms": values[-1] if n else None,
    }


def _index(events, kind, destinations, count, run):
    """Validate the envelope before interpreting missing receipts as packet loss."""
    if not isinstance(events, list):
        raise ValueError(f"{kind} log must be a list")
    by_stream = {stream: [] for stream in destinations}
    for i, event in enumerate(events):
        where = f"{kind} row {i + 1}"
        if not isinstance(event, dict) or event.get("event") != kind:
            raise ValueError(f"{where}: incorrect event type")
        for key in ("run", "stream", "seq", "sent_ns", "ns"):
            if type(event.get(key)) is not int:
                raise ValueError(f"{where}: invalid {key}")
        if event["run"] != run or event["stream"] not in destinations:
            raise ValueError(f"{where}: unexpected run or stream")
        if not 0 <= event["seq"] < count:
            raise ValueError(f"{where}: sequence out of range")
        if event.get("endpoint") not in ENDPOINTS:
            raise ValueError(f"{where}: unknown endpoint")
        if not 0 <= event["sent_ns"] <= event["ns"]:
            raise ValueError(f"{where}: inconsistent monotonic timestamps")
        by_stream[event["stream"]].append(event)
    return by_stream


def _first_streak(sent, delivered, ready_ns, streak):
    # Sequence order avoids treating packet N+2 as consecutive with N after N+1
    # was lost. Use receipt timestamps, not the order files happened to be read.
    consecutive = 0
    last_ns = -1
    for seq, event in enumerate(sent):
        ns = delivered.get(seq)
        if event["sent_ns"] < ready_ns or ns is None:
            consecutive = 0
            continue
        consecutive = consecutive + 1 if ns >= last_ns else 1
        last_ns = ns
        if consecutive == streak:
            return seq - streak + 1
    return None


def _score(tx, rx, target, ready_ns, budget_ms, streak):
    """Compute a single stream's metrics and assertion failures."""
    counts = Counter(event["seq"] for event in rx)
    duplicates = len(rx) - len(counts)
    misdirected = sum(event["endpoint"] != target for event in rx)
    delivered = {e["seq"]: e["ns"] for e in rx if e["endpoint"] == target}
    lost = len(tx) - len(delivered) if target != "drop" else 0
    errors = []
    if duplicates:
        errors.append(f"{duplicates} duplicate receipts")
    if misdirected:
        errors.append(f"{misdirected} unexpected receipts (expected {target})")

    first = recovery_ms = post_lost = None
    if target == "guest" and ready_ns is not None:
        unique = {seq: ns for seq, ns in delivered.items() if counts[seq] == 1}
        first = _first_streak(tx, unique, ready_ns, streak)
        if first is None:
            errors.append(f"no recovery streak of {streak} packets")
        else:
            recovery_ms = (unique[first] - ready_ns) / NS_PER_MS
            if recovery_ms > budget_ms:
                errors.append(f"recovery exceeded {budget_ms:g} ms budget")
            post_lost = sum(seq not in delivered for seq in range(first, len(tx)))
            if post_lost:
                errors.append(f"{post_lost} packets lost after recovery")
    elif lost:
        errors.append(f"{lost} packets lost")

    return {
        "destination": target,
        "sent": len(tx),
        "received": len(rx),
        "lost": lost,
        "duplicates": duplicates,
        "misdirected": misdirected,
        "recovery_ms": recovery_ms,
        "first_recovered_seq": first,
        "post_recovery_lost": post_lost,
    }, errors


def evaluate(sent: list[dict], received: list[dict], destinations: dict[int, str],
             count: int, run: int, ready_ns: int | None = None,
             budget_ms: float = 5000.0, streak: int = 10) -> dict:
    """Check a hand-written delivery contract against logs from one trial.

    The caller checks process health. Missing sender evidence invalidates the
    trial. Missing receiver events from a healthy receiver are observable loss.
    A readiness timestamp permits guest loss only before sustained recovery.
    """
    try:
        if not isinstance(destinations, dict) or not destinations or any(
            type(k) is not int or k <= 0 or v not in (*ENDPOINTS, "drop")
            for k, v in destinations.items()
        ):
            raise ValueError("invalid stream contract")
        if any(type(n) is not int or n <= 0 for n in (count, run, streak)):
            raise ValueError("count, run and streak must be positive integers")
        if ready_ns is not None and (type(ready_ns) is not int or ready_ns < 0):
            raise ValueError("invalid readiness timestamp")
        if type(budget_ms) not in (float, int) or not isfinite(budget_ms) or budget_ms < 0:
            raise ValueError("invalid recovery budget")

        tx = _index(sent, "sent", destinations, count, run)
        rx = _index(received, "received", destinations, count, run)
        streams, errors = {}, []
        for stream, target in destinations.items():
            rows = sorted(tx[stream], key=lambda e: e["seq"])
            if len(rows) != count or any(e["seq"] != i for i, e in enumerate(rows)):
                raise ValueError(f"stream {stream}: incomplete or duplicate sender evidence")
            if len({e["endpoint"] for e in rows}) > 1:
                raise ValueError(f"stream {stream}: sender changed")
            if any(a["sent_ns"] > b["sent_ns"] for a, b in zip(rows, rows[1:])):
                raise ValueError(f"stream {stream}: sender clock moved backward")
            if any(e["sent_ns"] != rows[e["seq"]]["sent_ns"] for e in rx[stream]):
                raise ValueError(f"stream {stream}: send timestamp mismatch")
            if target == "guest" and ready_ns is not None:
                if sum(e["sent_ns"] >= ready_ns for e in rows) < streak:
                    raise ValueError(f"stream {stream}: insufficient probes after readiness")
            metrics, issues = _score(rows, rx[stream], target, ready_ns, budget_ms, streak)
            streams[str(stream)] = metrics
            errors.extend(f"stream {stream}: {issue}" for issue in issues)
        return {"status": "fail" if errors else "pass", "errors": errors, "streams": streams}
    except ValueError as exc:
        return {"status": "inconclusive", "errors": [str(exc)], "streams": {}}
