"""Offline HTML report. All values come from the supplied trial evidence."""

from html import escape
from itertools import groupby


CSS = """
*{box-sizing:border-box}
:root{--ink:#132f38;--muted:#526773;--rule:#cedad8;--teal:#09776c;--rust:#a84022}
body{background:#f8f9f6;color:var(--ink);font:16px/1.55 system-ui,sans-serif;margin:0}
main{max-width:1110px;margin:auto;padding:28px min(5%,54px) 48px}
header,.head,.key,footer{display:flex;align-items:center;justify-content:space-between;
 gap:6px 22px;flex-wrap:wrap}
header{border-bottom:2px solid var(--ink);padding-bottom:14px;margin-bottom:36px}
strong.brand{display:flex;align-items:center;gap:10px;font-size:21px;letter-spacing:-.6px}
.meta,.kicker,th,dt,small,footer,.badge,.num,.trace{font:13px/1.55 ui-monospace,Consolas,monospace}
.meta,small,footer{color:var(--muted);overflow-wrap:anywhere}
.kicker,th,dt,.badge{font-size:11px;letter-spacing:1.2px;text-transform:uppercase;font-weight:700}
.kicker,.pass{color:var(--teal)}
.fail,.fault,.loss{color:var(--rust)}
h1,h2,h3,p,dd,dl{margin:0}
h1{font:normal clamp(36px,5vw,54px)/1.12 Georgia,serif;letter-spacing:-1.5px;margin:8px 0 12px}
p{max-width:80ch;color:var(--muted)}
h2{font-size:20px;letter-spacing:-.45px}
h3{font-size:17px;overflow-wrap:anywhere}
section{margin-top:32px}
dl{display:grid;grid-template-columns:repeat(5,1fr);background:#e6efec;
 padding:18px 20px;gap:16px;margin-top:24px;border-top:2px solid var(--teal)}
dt,th{color:var(--muted)}
dd{font-size:clamp(20px,2.2vw,26px);letter-spacing:-.6px;font-weight:600;font-variant-numeric:tabular-nums}
.key{justify-content:flex-start;color:var(--muted);font-size:12px}
.key b{display:inline-block;width:14px;height:10px;margin-right:5px;background:var(--teal)}
.key .lost{background:repeating-linear-gradient(-45deg,#f3d6ca 0 3px,var(--rust) 3px 5px)}
.key .marker{background:var(--ink);width:2px;height:13px;vertical-align:middle}
article{padding:16px 0;border-top:1px solid var(--rule);margin-top:14px;break-inside:avoid}
.tracks{display:grid;grid-template-columns:52px 1fr auto;align-items:center;gap:5px 12px;margin:11px 0}
.tracks svg{display:block;width:100%;height:16px;min-width:0}
.num{text-align:right;white-space:nowrap}
.trace{font-size:12px;color:var(--muted)}
.ledger{overflow:auto;margin:12px 0;border-block:1px solid var(--rule)}
table{width:100%;border-collapse:collapse;white-space:nowrap;text-align:right;font-size:14px}
th,td{padding:10px 8px} th{background:#e9efed}
td{border-top:1px solid #dde5e3;font-variant-numeric:tabular-nums}
th:first-child,td:first-child{text-align:left}
tr:nth-child(even){background:#f2f5f3}
.notes td{text-align:left;white-space:normal;overflow-wrap:anywhere;color:var(--rust)}
footer{margin-top:32px;padding-top:12px;border-top:1px solid var(--rule);font-size:12px}
@media(max-width:760px){dl{grid-template-columns:repeat(3,1fr)}.key{gap:5px 12px}}
@media(max-width:510px){dl{grid-template-columns:1fr 1fr}.tracks{gap:4px 6px}.meta{font-size:11px}}
@media print{body{background:white;print-color-adjust:exact}main{padding:0}.ledger{overflow:visible}
 th,td{padding:5px 3px;font-size:10px}tr{break-inside:avoid}}
"""


def _text(value):
    return escape(str(value))


def _ms(value):
    return "—" if value is None else f"{float(value):.3f}"


def _observed(trial, role):
    """Count a repeated sequence once. Duplicate checks belong to the oracle."""
    return {i for i in trial[f"{role}_seqs"] if 0 <= i < trial["count"]}


def _track(trial, role, key):
    count = trial["count"]
    received = _observed(trial, role)
    ready = trial["ready_seq"] if role == "guest" else None
    # Group adjacent receipts so a long, healthy stream costs a single rectangle.
    bars = []
    if count:
        for present, group in groupby(range(count), received.__contains__):
            start = next(group)
            length = 1 + sum(1 for _ in group)
            color = "#09776c" if present else f"url(#loss{key})"
            bars.append(f'<rect x="{1000*start/count:.4f}" width="{1000*length/count:.4f}" '
                        f'y="1" height="14" fill="{color}"/>')
        if ready is not None and 0 <= ready < count:
            x = 1000 * ready / count
            bars.append(f'<path d="M{x:.4f} 0v16" stroke="#fff" stroke-width="6"/>'
                        f'<path d="M{x:.4f} 0v16" stroke="#132f38" stroke-width="2" '
                        'vector-effect="non-scaling-stroke"/>')
    missing = count - len(received)
    return f"""
    <span class="trace">{role.title()}</span>
    <svg role="img" aria-label="{role.title()} delivery, {missing} missing"
         viewBox="0 0 1000 16" preserveAspectRatio="none">
      <defs><pattern id="loss{key}" width="11" height="16" patternUnits="userSpaceOnUse">
        <rect width="11" height="16" fill="#f3d6ca"/>
        <path d="M-5 16L6 0M6 16L17 0" stroke="#a84022" stroke-width="3"/>
      </pattern></defs>{''.join(bars)}
    </svg>
    <span class="num {'loss' if missing else ''}">{len(received)} / {count}</span>"""


def _verdict(trial):
    if trial["status"] != "pass":
        return '<span class="badge fail">Failed</span>'
    if trial["expected_fault"]:
        return '<span class="badge fault">Fault detected</span>'
    return '<span class="badge pass">Passed</span>'


def _timeline(trial, index):
    ready = trial["ready_seq"]
    count = trial["count"]
    details = [f"Guest port {_text(trial['mapping_after']['guest'])}",
               f"Output {_text(trial['output'])}", f"{_text(trial['guest_hits'])} rule hits"]
    if ready is not None and 0 <= ready < count:
        delivered = sum(i >= ready for i in _observed(trial, "guest"))
        details.extend([f"Ready at #{ready}", f"{delivered}/{count-ready} delivered from #{ready}"])
    return f"""
    <article><div class="head"><h3>{_text(trial['name'])}</h3>{_verdict(trial)}</div>
      <div class="tracks">{_track(trial, 'host', 2*index)}{_track(trial, 'guest', 2*index+1)}</div>
      <div class="trace">{' · '.join(details)}</div>
    </article>"""


def _row(t):
    before = _text(t["mapping_before"]["guest"])
    after = _text(t["mapping_after"]["guest"])
    output = _text(t["output"])
    mismatch = "fault" if output != after else ""
    count = _text(t["count"])
    row = f"""
    <tr><td>{_text(t['name'])}</td><td>{before} → {after}</td>
    <td class="{mismatch}">{output}</td><td>{_text(t['guest_hits'])}</td>
    <td>{len(_observed(t, 'host'))}/{count}</td><td>{len(_observed(t, 'guest'))}/{count}</td>
    <td>{_ms(t['recovery_ms'])}</td><td>{_verdict(t)}</td></tr>"""
    if t["errors"]:
        messages = "<br>".join(map(_text, t["errors"]))
        row += f'<tr class="notes"><td colspan="8">{messages}</td></tr>'
    return row


def render(report: dict) -> str:
    """Return a standalone, script-free document. No live system access."""
    trials = report["trials"]
    summary = report["summary"]
    env = report["environment"]
    passed = sum(t["status"] == "pass" for t in trials)
    samples = summary["count"]
    metrics = (
        ("Trials passed", f"{passed} / {len(trials)}"),
        ("Median · ms", _ms(summary["median_ms"])),
        ("P95 · ms", _ms(summary["p95_ms"])),
        ("Maximum · ms", _ms(summary["max_ms"])),
        ("Timeouts", f"{summary['timeouts']} / {samples}"),
    )
    stats = "".join(f"<div><dt>{label}</dt><dd>{_text(v)}</dd></div>" for label, v in metrics)
    heading = ("No trials recorded" if not trials else
               "All checks passed" if passed == len(trials) else "Review failed checks")
    note = "The host stream monitors unrelated traffic while the guest path changes."
    faults = [t for t in trials if t["expected_fault"] and t["status"] == "pass"]
    if faults:
        t = faults[0]
        note = (f"The injected fault was detected. The controller targeted port {_text(t['output'])} "
                f"while the guest was on port {_text(t['mapping_after']['guest'])}. "
                "A matching switch rule alone cannot prove delivery.")

    # Keep campaigns compact. Always show the first failure if one exists.
    selected = list(range(len(trials)))
    if len(trials) > 6:
        focus = next((i for i, t in enumerate(trials) if t["status"] != "pass"), None)
        if focus is None:
            focus = max(selected, key=lambda i: trials[i]["recovery_ms"] or 0)
        selected = sorted({0, focus, len(trials) - 1})
    tracks = "".join(_timeline(trials[i], i) for i in selected)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PortProof · {_text(report['mode'])} · {heading}</title><style>{CSS}</style></head>
<body><main>
<header><strong class="brand"><svg width="32" height="28" viewBox="0 0 32 28" aria-hidden="true">
<path d="M0 6H18L25 13H32M0 22H8L16 14" stroke="#09776c" stroke-width="4" fill="none"/>
<path d="M18 22H32" stroke="#a84022" stroke-width="4"/></svg>PortProof</strong>
<span class="meta">{_text(env['kernel'])} · {_text(env['ovs'])}</span></header>
<div class="kicker {'fail' if passed != len(trials) else ''}">{_text(report['mode'])} / {heading}</div>
<h1>Packet delivery &amp; recovery</h1><p>{note}</p>
<dl>{stats}</dl>
<small>Recovery starts at verified readiness and ends at the first of ten consecutive receipts.
Figures exclude injected faults and unobserved recoveries. Probe spacing is 10 ms.</small>
<section><div class="head"><h2>Packet sequences</h2>
<div class="key"><span><b></b>Received</span><span><b class="lost"></b>Missing</span>
<span><b class="marker"></b>Guest ready</span></div></div>
<small>Showing {len(selected)} of {len(trials)} trials. Each row runs from sequence 0 to the final probe.</small>
{tracks}</section>
<section><h2>Trial ledger</h2><p>Guest port assignments before and after each trial, alongside the programmed output.</p>
<div class="ledger" role="region" aria-label="All trials" tabindex="0"><table>
<thead><tr><th>Trial</th><th>Guest port</th><th>Output</th><th>Rule hits</th><th>Host</th>
<th>Guest</th><th>Recovery · ms</th><th>Verdict</th></tr></thead>
<tbody>{''.join(_row(t) for t in trials)}</tbody></table></div>
<small>Delivery counts show unique received sequences over probes sent. A dash means no measured interval.
An expected fault passes only when the verification checks detect it.</small></section>
<footer><span>PortProof / Linux network verification</span><span>Software datapath · No hardware offload measurement</span></footer>
</main></body></html>"""
