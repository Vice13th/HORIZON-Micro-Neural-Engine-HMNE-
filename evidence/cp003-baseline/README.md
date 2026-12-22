# CP-003 probe hardening baseline and rollback

This directory was created before modifying the HMNE probe. The HMNE project directory is **not a Git checkout** (`git rev-parse` failed), so the byte-for-byte source copy here is the rollback basis; no branch/commit provenance is asserted.

## Baseline source copies

- `esp32_probe.py` — exact pre-change copy; SHA-256 `256560364C818E935B83FA7A9A8B93E236CC5ECE760B42160906F572094D4E4B`.
- `INTERFACE_CONTRACTS.md` — exact pre-change copy; SHA-256 `42E6F2C5B741872DFC7BF7F3E24060D5CE2CC1655A3F6E854C5B89D673FE8A01`.

Original files and snapshots had matching hashes immediately after the snapshot copy. Historical fixture, model binaries, logs, and all prior W0 evidence were left untouched. Before rollback, verify the destination is exactly this HMNE directory's `esp32_probe.py`, then restore only that file from this directory. `INTERFACE_CONTRACTS.md` was fingerprinted and copied for provenance but was not changed and should not be overwritten. Do not replace other project files.

## Pre-change check

`python esp32_probe.py --selftest` passed on Python 3.12.10 before source changes. This is only codec/probe logic against an in-memory fake device; it is not board or firmware evidence.

## Planned increment

Align the probe's argument validation, strict firmware-1.0 capability/heartbeat parsing, bounded heartbeat retention, simulated evidence labels, and overall pass criteria with `INTERFACE_CONTRACTS.md`; add standard-library-only deterministic fake-link tests. No firmware, numerical core, binary fixtures, device state, flash, or wire IDs are changed.
