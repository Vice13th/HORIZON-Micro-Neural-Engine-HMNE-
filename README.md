# CP003 publication checkpoint
Imported selected local probe sources, tests, contracts and rollback evidence from the non-Git HMNE directory. Remote baseline contained only LICENSE. This is a review branch, not a reconstruction of missing original trainer history.
19 host tests passed; no new physical board test. Current probe accepts firmware 1.0 only, while Horizon deployed firmware 1.2. Compatibility is a P0 open issue. No hardware gate is closed.
Horizon companion checkpoint: https://github.com/Vice13th/Horizon/commit/94bbabe482f1c4ade5d389f54850a78a4009a98e
Raw logs, model binaries, private device evidence and unreviewed historical fixtures are not included in this import.

## Current HMNE 1.3 checkpoint

See [integration report](docs/HANDOFF_HMNE13_2026-12-22.md) and [Horizon source](https://github.com/Vice13th/Horizon/commit/ab8b486091106c10cda3f57261e16e800b23a035). Independent FP32 trainer: 20/20 physical trials, 2612 ms; INT8 unchanged. TCP repeated tests passed 3/3; BLE reconnect timeout remains open. Earlier CP003 status is historical.
