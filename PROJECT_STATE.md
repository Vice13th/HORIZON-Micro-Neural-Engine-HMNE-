# HMNE — PROJECT STATE

Checkpoint **CP-001** · 2026-12-14 · first record for this workstream (nothing earlier to supersede) · doubles as the handoff.
Author: Claude, one sandbox session. Every statement is either read from a named source, or executed here with the command and log named. Anything else is marked UNVERIFIED or UNKNOWN.

## Status in one paragraph

The uploaded `hmne_xor_int8_ref.c` cannot be built or run as delivered: line 46 does `#include "hmne_xor_ref.c"` (the FP32 training reference), and that file is not in the upload, not on any branch of the public repo, and not on this machine (**B-1**). I did not reproduce or imitate the original trainer. I wrote a clearly labelled independent stand-in (`verification/fixture_fp32_NOT_ORIGINAL.c`) and ran the **unmodified** INT8 file against it, plus extra checks of my own. On those fixture models the file's own criteria A–H hold, and its integer path, container and loader behave as documented. The audit found two items worth fixing before reuse (F-02, F-03) and several hygiene findings (`KNOWN_ISSUES.md`). **Still UNVERIFIED:** criterion D with the original training configuration, anything on Xtensa/ESP32, anything on hardware.

## Environment actually used

| Item | Value |
|---|---|
| Machine | sandbox, Linux 6.18 x86-64, 1 core; `-march=native` resolves to sapphirerapids (FMA, AVX2, AVX-512 present) |
| Tools | gcc/g++ 13.3.0 (Ubuntu 24.04), Python 3.12.3. Not present: clang, cppcheck, CMake, arduino-cli, any Xtensa toolchain |
| Device | none reachable (no serial, no ESP32) |
| Repo access | public clone of github.com/Vice13th/Horizon, read-only use, no commits made |
| Network | the sandbox's configured allow-list only (github.com, PyPI, npm, …) |

## 1 Repository (G01)

- Remote HEAD / default branch: `feature/horizon-observatory-source-2026-12-05` @ `73ffec30e703dc1386b6f1cd4e9e9480d06cb74b` (2026-12-06, "feat(export): ship bounded GNSS spool and alpha.2 docs"). 8 branches and tag `v2.0.0-alpha.2-navlab.20261209`; full list in `verification/evidence/repo_inventory.txt`.
- **No HMNE sources anywhere on the remote**: no file named `*hmne*`, `*hnn8*` or `*xor*` on any branch. One prose mention on the default branch, `docs/research/NEURAL_GNSS_RESEARCH_REGISTER.md:147`, cites a Notion record "Horizon Neural Engine — Base-training research — 2026-11-07" and states that no training or inference had occurred.
- The directive's worktree `C:\Users\Amirs\copilot-worktrees\Horizon\vice13th-ideal-bassoon` is **not reachable** from here. Its branch, commit and uncommitted files are UNKNOWN; the HMNE files most likely live only there.
- No gate numbering exists in the public docs (0 matches). G01–G35 are adopted provisionally; the INT8 file's header says "Gates 06 and 07", which matches G06 and G07.

## 2 Existing system HMNE must plug into (read from the repo; executed only where marked)

- **Android app** (Kotlin, `app/`, package `horizon.observatory`): `acquisition/microcontroller/MicrocontrollerController.kt`, `MicrocontrollerProtocol.kt`, `ui/MicrocontrollerControlScreen.kt`. Not built here.
- **ESP32 coprocessor** (`firmware/esp32-horizon-coprocessor/`, Arduino sketch; documented build `arduino-cli compile --fqbn esp32:esp32:esp32`): UART 115200 8-N-1; HELLO→CAPABILITIES, PING→PONG, periodic HEARTBEAT (uptime, AP stations, free heap, minimum free heap); COMMAND returns an error; Wi-Fi SoftAP only if a local `secrets.h` supplies a password. **Not compiled here.**
- **Protocol v1** (firmware README): 11-byte header (version, type, flags, u16 sequence, u16 payload length, u32 device ms), **max payload 128 bytes**, CRC-16/CCITT-FALSE little-endian, COBS framing with 0x00 terminator, duplicate/stale sequence rejection. Types: HELLO, CAPABILITIES, HEARTBEAT, PING, PONG, COMMAND, ACK, TELEMETRY, ERROR. Design consequence (arithmetic, not tested): a 356-byte INT8 blob needs at least 3 frames, so G16/G17 need a chunked, integrity-checked transfer.
- `neural-lab/` and `neural-lab-contracts/` hold only `build.gradle.kts`.
- `docs/architecture/ANDROID_ESP32_SYSTEM_ARCHITECTURE.md` and the other docs were **not read** in this checkpoint.

## 3 Evidence executed in CP-001

| ID | What was run | Result | Log |
|---|---|---|---|
| E-1 | Public clone, fetch of all 8 branches, filename and content search for HMNE/HNN8/XOR | no HMNE sources (§1) | `evidence/repo_inventory.txt` |
| E-2 | `gcc -std=c99 -O2 -ffp-contract=off -Wall -Wextra -Wpedantic hmne_xor_int8_ref.c -lm` exactly as the file documents | **fails**: `fatal error: hmne_xor_ref.c: No such file or directory`; `find / -name 'hmne_xor_ref*'` finds nothing | transcript |
| E-3 | Existing `FrameCodecTest` (repo's host test) built with g++ 13.3, C++17, `-Wall -Wextra -Wpedantic -Werror`, plain and ASan+UBSan | "8 test groups passed", exit 0, both | `evidence/frame_codec_host_test.txt` |
| E-4 | **Unmodified** INT8 reference vs the **fixture** trainer, 5 builds: -O0, -O2, -O3 (all `-Werror`, F-05 tolerated), -O1 + ASan + UBSan (`-fno-sanitize-recover=all`, F-06 tolerated), -O2 `-march=native -ffp-contract=fast` | exit 0 in all five; A–H hold on fixture models (below) | `evidence/O*.log` |
| E-5 | Extra checks VK-1…VK-5 (below), same five builds | 0 failures | same logs |
| E-6 | Independent stdlib-Python decoder (zlib CRC32, re-serialisation, multiplier and LUT re-derivation, all 65,536 int8 inputs) | all checks pass, 65,536/65,536 logits identical | `evidence/full_driver_output.txt` |
| E-7 | SHA-256 of the three headline artifacts across the five builds | one digest per artifact (FMA probe emitted 19 FMA instructions; `-ffp-contract=off` build 0) | `evidence/full_driver_output.txt` |
| E-8 | ASan + UBSan | no report; 33 sanitizer symbols confirmed in the binary | `evidence/O1_asan_ubsan.log` |
| E-9 | Static checks | extended warning census on the INT8 file: 1 (`-Wtype-limits`); `gcc -fanalyzer`: 0 | `evidence/full_driver_output.txt` |

**Reference criteria on fixture models (20 seeds):** A CRC32 check value `0xCBF43926` PASS · B requantization vs real-valued reference, 0 of 131,072 differ PASS · C accumulator bound PASS (worst layer 1: 37,071; layer 2: 97,550) · D fixture FP32 converged 20/20 and INT8 4/4 on XOR 20/20 (**fixture, not the original configuration**) · E 0 saturation events · F worst decision agreement 99.09% · G round trip exact 20/20 · H 4,538 truncation/extra-byte/bit-flip cases, 0 accepted; 19 CRC-repaired tamper cases, all rejected with the expected status. Blob sizes 148 B (FP32) and 356 B (INT8), as specified.

**Extra checks (mine):** VK-1 right shift is arithmetic for int32 and int64, float is binary32-shaped, `sizeof(QModel)` = 340 · VK-2 every one of the 65,536 int8 inputs, every seed: 0 mismatches vs an independent int64/floor-division graph; declared domain [0,127]² (327,680 points): 0 saturation events · VK-3 `requant_i8` equals a floor-division reference in 3,400,127 cases (exhaustive window, INT32 and 2^62 corners, 3M random triples) · VK-4 outputs untouched on every rejection; 200,000 INT8 and 100,000 FP32 CRC-repaired mutants: no crash, every accepted model re-encodes byte-identically and agrees with the independent graph (707,072 inference checks).

**What this does NOT show:** criterion D for the original trainer (its seeds, learning rate, initialisation and convergence rule are unknown here); behaviour on Xtensa (shift semantics and floating point verified only on x86-64 GCC); anything on a board. Fixture numbers must never be quoted as original-trainer results.

## 4 Blockers

- **B-1** `hmne_xor_ref.c` unavailable → blocks G05, the original-trainer evidence for G06, and criterion D. Needs: the file, or the HMNE branch/commit.
- **B-2** No ESP32 reachable → blocks G02 and every hardware status (G11–G15, G31).
- **B-3** No Xtensa toolchain or arduino-cli in the sandbox, and Espressif/Arduino hosts are not on its allow-list → `TARGET COMPILED` unreachable until resolved. GitHub-hosted release assets may be reachable; untested.

## 5 Decisions

- **D-1** The uploaded file stays byte-identical (sha256 `eff0c4646a16ee14b257db45c06f0f467f81632b9faa4ac7264f2794fec5de6f`, re-printed by every driver run). No fix is applied until the original-trainer baseline exists; fixes then land as separate small changes guarded by this kit.
- **D-2** The fixture is a separate file, copied under the include name only into a scratch directory, and every run prints a banner saying so. Never ship it as `hmne_xor_ref.c`.
- **D-3** Warning policy: documented flags plus `-Werror`, tolerating exactly F-05 (and F-06 in the sanitizer build) so any other warning fails the build.
- **D-4** Gate numbering stays provisional until the user's own numbering is seen.

## 6 Next actions (ordered)

1. **You:** attach `hmne_xor_ref.c`, or push the HMNE work to a branch of the repo, and say whether the worktree holds other uncommitted HMNE files.
2. Run `VK_FP32_REF=<path>/hmne_xor_ref.c bash verification/run_fixture_checks.sh <path>/hmne_xor_int8_ref.c out`: A–H with the original (G05/G06), then retire the fixture and record the result here.
3. G04: separate the numerics core from the host reference, applying F-02…F-06 one change at a time under the kit.
4. G02: a host-side probe for the real board (HELLO→CAPABILITIES/HEARTBEAT plus `esptool` chip and flash identity), cross-checked against the repo's own codec; it has to run on your machine.
5. G11: try an Xtensa cross-compile of the portable core (B-3).

## 7 Reproduce

```
bash verification/run_fixture_checks.sh /path/to/hmne_xor_int8_ref.c out       # ~20 s; fixture trainer
VK_FP32_REF=/path/to/hmne_xor_ref.c bash verification/run_fixture_checks.sh …  # original trainer
g++ -std=c++17 -Wall -Wextra -Wpedantic -Werror -Ifirmware/esp32-horizon-coprocessor/protocol \
    firmware/tests/host/FrameCodecTest.cpp firmware/esp32-horizon-coprocessor/protocol/FrameCodec.cpp
```

## Current HMNE 1.3 checkpoint

See [integration report](docs/HANDOFF_HMNE13_2026-12-22.md) and [Horizon source](https://github.com/Vice13th/Horizon/commit/ab8b486091106c10cda3f57261e16e800b23a035). Independent FP32 trainer: 20/20 physical trials, 2612 ms; INT8 unchanged. TCP repeated tests passed 3/3; BLE reconnect timeout remains open. Earlier CP003 status is historical.
