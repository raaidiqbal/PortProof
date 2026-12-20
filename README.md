# PortProof

**Does a switch rule that counted 600 packets prove the application received them?** In this lab the rule counted 600 and the guest received just 16. Changing how the controller resolves one port restored sustained delivery.

[Defect investigation](docs/incident.md) · [Demo results](evidence/demo/summary.md) · [100-cycle data](evidence/cycles.csv) · [Test plan](docs/verification.md)

PortProof is a Python and C++17 network verification lab for Linux. It measures recovery when an Open vSwitch (OVS) interface is detached and comes back with a new OpenFlow number. The regression is deliberately injected in this project's controller. It is **not an NVIDIA or OVS product defect**.

## Inspect the evidence in a minute

Open `evidence/demo/index.html` locally. The upper track shows a concurrent host stream and the lower track shows the guest. The vertical mark identifies the first guest probe sent after the new mapping was verified.

| Recorded experiment | Guest output / live port | Host received | Guest received | Recovery after readiness |
| --- | ---: | ---: | ---: | ---: |
| Steady state | 3 / 3 | 60 of 60 | 60 of 60 | — |
| Stale assignment | 3 / 4 | 600 of 600 | 16 of 600 | No recovery in 5 s |
| Rediscovery | 4 / 4 | 600 of 600 | 598 of 600 | 15.38 ms |

The [stale trace](evidence/demo/stale/trace.txt) says `Nonexistent output port`. The [repaired trace](evidence/demo/repaired/trace.txt) selects port 4. The [actual receipts](evidence/demo/repaired/events.ndjson) establish delivery. The traces describe what the switch would do with a matching packet.

### Repeatability

In 100 fresh topologies, **100 of 100** reconnections met a 300 ms recovery budget. Median recovery was **17.75 ms**, p95 **25.07 ms**, and maximum **35.77 ms**. The guest received 8,300 of 8,500 probes, with all 200 missing probes before recovery. The host received 8,500 of 8,500. No duplicates or misdirected receipts were observed.

These are local Ubuntu 24.04 WSL2 measurements with Linux 6.6.87.2 and Open vSwitch 3.3.9. Samples are spaced 10 ms apart. Recovery ends at the first receipt in a streak of 10, timed from the verified new mapping. Time spent detaching and reattaching is reported separately in [cycles.csv](evidence/cycles.csv). This is an application-level experiment with software switching. It cannot establish hardware performance.

## Reproduce

**Offline** · From the project directory with Python 3.10 or later, run the command below. This also works on Windows with `python`. Replay checks the raw event log, rule dump, trace and recorded verdicts without administrator rights. It assumes the recorded topology and readiness timestamps are genuine.

```sh
python3 -B -m portproof.replay evidence/demo
```

**Live** · Use a disposable Ubuntu 24.04 machine or WSL2 with systemd and a kernel supporting Open vSwitch, namespaces and veth. The commands below install the required packages. On a configured system begin with `make test`. There are no pip dependencies.

```sh
sudo apt-get update
sudo apt-get install --no-install-recommends g++ make python3 iproute2 openvswitch-switch tcpdump
sudo systemctl start openvswitch-switch
make test
make doctor
make demo
```

The Makefile builds the probe as the current user. Network targets use sudo for temporary network namespaces, a new private OVS bridge and capture on a virtual interface. The lab uses only synthetic traffic. It never attaches a physical NIC. Review the code before running privileged targets. If the kernel lacks the OVS module, choose an Ubuntu VM with the matching kernel modules.

| Command | What it runs |
| --- | --- |
| `make test` | 68 unit and UDP loopback tests. No root privileges needed. |
| `make doctor` | Check tooling, create private ports, read their assignments and verify teardown. |
| `make demo` | Baseline, confirmed negative control and repaired behavior. An unexpected pass of the broken path fails the demo. |
| `make regression` | Baseline, repaired mapping, repeated reconciliation, link flap and controller reconstruction. |
| `make shutdown-test` | Two live tests covering a stopped receiver and interruption during traffic. |
| `make campaign CYCLES=100` | Repeated port replacement with a new topology for every trial. |

Each workload writes a timestamped folder under `reports/` with a standalone HTML report, JSON, Markdown, JUnit XML and per-trial evidence. Demo and regression runs include packet captures. If infrastructure fails, check `INCOMPLETE.txt`. An incomplete run cannot pass. The workflow in [verify.yml](.github/workflows/verify.yml) separates unprivileged pull-request tests from integration jobs on pushes and manual runs.

## Architecture

```text
                 Controller → OVSDB assignments → OpenFlow bundle
                                                     │
uplink namespace ── veth ─── Linux OVS bridge ───────┼── veth ── host namespace
                                                     └── veth ── guest namespace
  C++ probes in all namespaces → event logs → independent delivery checks → reports
```

- [Topology](portproof/lab.py) creates the three isolated IP stacks, fixes neighbor entries, verifies assignments and inventories resources after teardown.
- [Controller](portproof/controller.py) resolves interface identities, installs explicit forwarding rules and denies host-to-guest traffic.
- [Probes](cpp/probe.cpp) transmit sequence-numbered UDP datagrams containing a run ID, stream ID and Linux monotonic timestamp.
- [Oracle](portproof/oracle.py) tests intended delivery independently of installed forwarding rules. [Trial logic](portproof/trial.py) requires agreement between packet evidence and switch state.
- [Replay](portproof/replay.py) recomputes the saved decisions offline. [HTML reports](portproof/view.py) are self-contained.

### Connection to BlueField

The topology borrows the roles in NVIDIA's [kernel representor model](https://docs.nvidia.com/networking/display/bluefieldbsp454/kernel-representors-model.pdf). The three virtual links stand in for an uplink, host physical function and guest virtual function. NVIDIA describes the Arm-side switch and hardware forwarding paths in its [DPU operation guide](https://docs.nvidia.com/networking/display/bluefieldbsp454/dpu-operation.pdf). PortProof runs on a single Linux kernel. It makes no claim to test a BlueField card, Arm firmware, real SR-IOV, PCIe enumeration or hardware offload.
