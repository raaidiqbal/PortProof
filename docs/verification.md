# Verification plan

## Contracts and observed coverage

Each row states the observable condition a reviewer can try to falsify. The normal runs in [regression.html](../evidence/regression.html) and the [negative control](../evidence/demo/summary.md) use the same C++ probe.

| ID | Method | Acceptance condition |
| --- | --- | --- |
| NET-01 | Baseline | All four allowed directions between uplink and endpoints deliver each sequence exactly once. |
| NET-02 | Baseline | All 60 host-to-guest probes hit the explicit deny rule. No matching receipt is recorded and the other paths stay live. |
| REC-01 | Repaired | A different guest port is observed. The first of ten consecutive guest receipts lands within budget, without subsequent loss. |
| REC-02 | Stale | A complete sender log, healthy host and receivers, stale output, 600 rule hits, drop trace and zero post-ready guest receipts must agree. |
| REC-03 | Reconcile | Three consecutive policy installations preserve exactly one rule per cookie and steady delivery. |
| REL-01 | Link | A real link-down event interrupts the guest, followed by recovery with the host stream intact. |
| REL-02 | Restart | A fresh controller object initialized with an obsolete assignment discovers the current assignment. This models a logical restart within the runner process. |
| LAB-01 | Shutdown tests | Stopping a receiver invalidates a run. Interrupting traffic releases all owned processes, links, bridges and namespaces. |
| MAN-01 | [Manual investigation](incident.md) | A reviewer locates the divergent output and reproduces the result using the saved evidence. The walkthrough is available for independent review. |

## Measurement protocol

The probes use a shared Linux monotonic clock with an intended 10 ms spacing. Each record identifies the trial, stream, sequence and endpoint. The runner starts listeners first, sends continuous probes, waits about 150 ms and applies the event. The host control stays active. The event ends when OVSDB shows the requested new port, or when carrier returns for a link test. Controller reconciliation and the remaining delivery delay are included in the recovery measurement. User-space scheduling and probe spacing limit precision.

Recovery requires ten consecutive guest packets sent at or after readiness. The metric uses the first receipt of that streak. A duplicate, wrong endpoint or later gap fails the trial. A receiver process failure, invalid port mapping or corrupt sender evidence prevents a pass. Delivery logs measure application observations. They do not count every frame seen by any interface.

- **Demo and regression** use 60 probes per stream at steady state and 600 per stream under disruption. The recovery budget is five seconds.
- **Campaign** uses 85 probes per stream and a tighter 300 ms target with a fresh bridge and namespaces each time. The 100 trials repeat port reassignment. The separate link-down test runs once per regression invocation. No campaign PCAP is collected.
- **Statistics** use the median and nearest-rank 95th percentile of observed recoveries. Missing recoveries are counted separately. Deliberate negative controls are excluded. All raw campaign times appear in [cycles.csv](../evidence/cycles.csv).

## Failure handling

A failed assertion produces a nonzero exit and a failed JUnit case. Missing infrastructure interrupts the workload. The runner records an incomplete marker if it already created a report directory. Fix the environment and rerun the whole command. Never merge a partial run into a completed campaign.

The reference runs used Python 3.12.3, g++ 13.3.0, OVS 3.3.9 and the WSL2 kernel on Ubuntu 24.04. The privileged WSL process could not resolve the Windows working tree's Git revision. The saved JSON records that as unavailable. The original campaign ran from local revision 9418403. The final demo and regression ran at 8d48c82. The stricter verdict checks in the second revision also passed when replayed against the campaign logs.

## Boundaries

A namespace shares the host kernel. It is a separate network stack, not a virtual machine. A later VM tier could repeat the delivery contract using QEMU, virtio-net and TAP. A physical-device tier would require separate checks of driver and firmware versions, representor assignments, hardware counters and offload state. Neither tier is part of these results.
