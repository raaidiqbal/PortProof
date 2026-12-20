# PP-001 · Missing guest traffic after port replacement

**Resolved in the lab controller.** The faulty branch remains available as a negative control. Scope is the isolated software datapath.

## Symptom

The application stopped receiving guest traffic after a reattachment. Host traffic continued. Both switch rules counted 600 matching packets. The controller's configuration operation returned success.

## How to reproduce

Run `make demo` from the repository root. Inspect the new `reports/demo-*/stale/` directory, or use the [saved run](../evidence/demo/stale/result.json). The guest's IPv4 address and socket survive reattachment. Its OpenFlow port number changes from 3 to 4. The faulty mode intentionally uses the old mapping.

| Observation | What it rules out |
| --- | --- |
| Uplink probes sent 600 guest datagrams and the [packet capture](../evidence/demo/stale/uplink.pcap) records them. | Sender failed to emit the test traffic. |
| The concurrent host stream delivered 600 of 600 packets. | Complete loss of uplink connectivity. |
| The guest received sequences 0–15. The receiver stayed alive through the measurement. | Failure to start the guest listener. |
| The [switch dump](../evidence/demo/stale/after.txt) shows cookie 0x2 matching 600 packets and outputting to 3. | The guest flow never matched. |
| The live assignment was 4. The [trace](../evidence/demo/stale/trace.txt) shows a missing output port followed by a drop. | A successful match implies successful forwarding. |

The first probe sent after verified reassignment was sequence **17**. No guest packet from 17 through 599 arrived in the stale case. The traffic evidence independently confirms the effect predicted by the trace.

## Root cause and correction

The controller treated a numeric OpenFlow port as stable identity. OVS permits an output action for an absent port. Its [documented behavior](https://docs.openvswitch.org/en/latest/ref/ovs-actions.7/#the-output-action) explains why a rule can install successfully and silently discard traffic.

The [repaired branch](../portproof/controller.py) looks up the current assignments, rejects invalid or duplicate numbers and replaces the rules as a bundle. In the corrected run the verified remap took **18.50 ms**. The receiver missed sequences 16 and 17, then received 18 through 599. Sustained delivery returned **15.38 ms after readiness**. These two intervals have different start points. The link change was deliberately disruptive.

## Manual check

1. Hide the trial name and start with the event log. Compare the last consecutive guest sequence with the concurrent host stream.
2. Count the guest traffic leaving the uplink with the command below. Compare that count with the guest rule in `after.txt`.
3. Check the rule's numeric output against `mapping_after.guest` in `result.json`. Confirm the forwarding decision in `trace.txt`. The final datapath port ID can differ from the OpenFlow port ID.
4. Record a suspected cause before reading the controller. Rerun the scenario after replacing the cached lookup. Verify continued host delivery and sustained guest recovery.

```sh
tcpdump -nr evidence/demo/stale/uplink.pcap 'udp and dst host 192.0.2.3' | wc -l
python3 -B -m portproof.replay evidence/demo
```

The test covers the absent-port case. A separate test would be needed to investigate reassignment of that number to another interface. No product bug or general hardware behavior is inferred.
