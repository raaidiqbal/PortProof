# PortProof · demo

Measured on Linux OVS. The stale trial passes only on verified fault detection.

| Trial | Verdict | Guest port | Output | Guest received | Host received | Recovery (ms) |
|---|---|---:|---:|---:|---:|---:|
| baseline | pass | 3 | 3 | 60/60 | 60/60 | — |
| stale | pass | 4 | 3 | 16/600 | 600/600 | — |
| repaired | pass | 4 | 4 | 598/600 | 600/600 | 15.375 |
