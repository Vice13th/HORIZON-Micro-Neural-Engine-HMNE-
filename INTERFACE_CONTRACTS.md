# HMNE interface contracts — CP-002 working increment

Owner: lead. Date: 2026-12-19. This freezes only the probe-safety increment; neural/runtime/deployment contracts remain pending recovery and review.

## Preserved legacy wire contract
Source: Appsource/firmware/esp32-horizon-coprocessor/protocol/MessageTypes.h and sketch, read in this session. Version 1; message IDs 1–9 unchanged; 128-byte payload ceiling. CAPABILITIES firmware 1.0 is exactly 17 bytes; HEARTBEAT has a legacy 5-byte prefix and current 13-byte heap form. No new command IDs allocated.

## Probe-safety module
Public seam: run_probe(link, heartbeats, timeout_s, pings, log). Link adapter provides bounded read_some(), write(), close(); real serial reads are capped to 4096 bytes. Tool is a host diagnostic, not an embedded runtime.

- Validate heartbeats 1..100, timeout finite (0,120], pings 0..20 before I/O.
- Validate exact known CAPABILITIES shape, protocol version, firmware 1.0, and payload limit before reporting capability success. Unknown versions are unsupported, never inferred as valid.
- Retain at most 100 heartbeat samples; count all valid heartbeats separately; malformed heartbeat payloads cannot become resource evidence.
- In-memory fake evidence must be tagged simulated, never measured_now.
- Require valid capabilities, requested valid heartbeat count, all requested PONG echoes without mismatch/error/timeout for overall success.
- Preserve no-command/no-flash behavior. Opening UART may reset board through driver control lines; do not describe it as guaranteed harmless.
- Tests cross the same seam using bounded fake adapters. No host-only test qualifies a physical board.

Rollback: restore esp32_probe.py from evidence/cp002-baseline/esp32_probe.py; remove only this increment's new tests after review. Historical fixture and binaries remain unchanged.

## Current HMNE 1.3 checkpoint

See [integration report](docs/HANDOFF_HMNE13_2026-12-22.md) and [Horizon source](https://github.com/Vice13th/Horizon/commit/ab8b486091106c10cda3f57261e16e800b23a035). Independent FP32 trainer: 20/20 physical trials, 2612 ms; INT8 unchanged. TCP repeated tests passed 3/3; BLE reconnect timeout remains open. Earlier CP003 status is historical.
