# CP-003 — read-only G02 probe safety increment

## Baseline and scope

HMNE at `D:\HorizonBorn\HORIZON-Micro-Neural-Engine-HMNE` is a plain directory, not a Git checkout (`git rev-parse --show-toplevel` failed). No branch or commit provenance is claimed. Before editing, exact byte copies of `esp32_probe.py` and `INTERFACE_CONTRACTS.md` were saved in [`evidence/cp003-baseline`](../evidence/cp003-baseline/README.md), with matching pre-edit SHA-256 fingerprints. The prior source self-test passed before changes. Existing fixtures, model binaries, firmware, logs, and earlier W0 evidence were not modified.

## Implementation

`esp32_probe.py` was updated to match the already recorded probe-safety contract:

- Reject invalid heartbeat count (1–100), non-finite/out-of-range timeout (0,120], and PING count (0–20) before transport I/O. The CLI validates before opening the UART.
- Accept CAPABILITIES only as the exact 17-byte firmware-1.0 contract with protocol v1, payload maximum 128, and AP-enabled flag exactly 0/1. Unsupported or malformed replies do not populate device capability evidence and do not trigger PINGs.
- Accept only exact legacy HEARTBEAT (5 bytes; no heap fields) or health HEARTBEAT (13 bytes; minimum free heap cannot exceed current free heap). Invalid heartbeat payloads are counted and excluded from measurements.
- Retain at most 100 recent valid heartbeat records while separately counting all valid frames observed. Real capability/heartbeat/PING measurements and in-memory simulation evidence receive distinct status labels; only the real `SerialLink` implementation defaults to `LIVE_SERIAL`.
- Overall `PASS` and CLI exit 0 require supported capabilities, the requested number of valid heartbeats, every requested exact PONG echo, and no communication error. Mismatched/error/missing replies fail the check. The existing `heartbeats_received` count is retained for compatibility but now means valid frames received.
- Cap each serial `read_some()` call to 4096 bytes. Preserve HELLO/PING/HEARTBEAT behavior; no COMMAND, flash, firmware, or wire message IDs were added. Port open can still reset a board via driver control lines and is not guaranteed harmless.

Added `test_esp32_probe.py` using only Python's standard library and bounded simulated links.

## Validation

Final verification passed on Python 3.12.10:

```powershell
python -m py_compile esp32_probe.py test_esp32_probe.py
python -m unittest test_esp32_probe.py -v
python esp32_probe.py --selftest
```

Results: syntax compilation succeeded; 19 standard-library unit tests passed (0 failures/errors); the existing codec/probe self-test passed all checks, including random frame round trips and burst frame retention. These are host-side tests of parser/probe logic, not firmware, serial hardware, ESP32 identity, or G02 hardware qualification. Do not run `pytest` across this directory on Windows: the pre-existing Linux-only `pty_device_test.py` imports `os.openpty()` during collection and is not a supported Windows test target.

## Rollback and remaining limits

To revert this increment, first verify the exact HMNE absolute paths, then restore only `esp32_probe.py` from `evidence/cp003-baseline/esp32_probe.py` and remove only the new `test_esp32_probe.py` and this CP-003 receipt. `INTERFACE_CONTRACTS.md` was not edited; keep both baseline copies and the rollback README as records.

No real port was opened, no physical board or firmware was probed, and no hardware gate advanced. The response does not authenticate device identity; CRC remains error detection only. A successful simulated run must never be cited as an ESP32 or hardware pass. Validation covers exact payload shapes, not independently verified firmware identity or reported physical chip properties.
