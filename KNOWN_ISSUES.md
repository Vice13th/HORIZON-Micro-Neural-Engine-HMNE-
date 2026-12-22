# HMNE — KNOWN ISSUES

Checkpoint **CP-001** · 2026-12-14. Line numbers refer to `hmne_xor_int8_ref.c` as uploaded (sha256 `eff0c4646a16ee14b257db45c06f0f467f81632b9faa4ac7264f2794fec5de6f`, 702 lines). Nothing in that file has been changed.

Severity: **S1** blocks a gate · **S2** fix before the code is reused beyond the XOR model · **S3** hygiene · **INFO** documented behaviour worth keeping in view.

## Blockers

| ID | Blocker | Blocks | Needed |
|---|---|---|---|
| B-1 | `hmne_xor_ref.c` (FP32 trainer, data, forward pass) is not available: not uploaded, not on any branch of the public repo, not on this machine | G05, original evidence for G06, criterion D | The file, or the HMNE branch/commit |
| B-2 | No ESP32 or serial access from the sandbox | G02, all hardware statuses | A run on the user's machine |
| B-3 | No Xtensa toolchain or arduino-cli; Espressif/Arduino hosts are not on the sandbox allow-list (GitHub release assets may be reachable; untested) | `TARGET COMPILED` | Toolchain access or a run on the user's machine |

## Findings

| ID | Sev | Finding | Evidence | Proposed change | Gate |
|---|---|---|---|---|---|
| F-01 | S1 | Not self-contained. Line 46 `#include "hmne_xor_ref.c"`; every standard header and every symbol (`N_IN`, `N_HID`, `N_SAMPLES`, `N_PARAMS`, `XOR_X`, `XOR_T`, `W1`…`B2`, `Config`, `RunResult`, `hmne_xor_config`, `train`, `forward`, `sigmoid_f`) arrives transitively | E-2: the documented build fails | After B-1: explicit standard includes and a small FP32 interface header | G04, G05 |
| F-02 | S2 | `die()` calls `exit(2)` inside `to_i8_checked`, `quantize_input` (the float→int8 input boundary) and `quantize_model` (lines 101–104, 152–156, 190–246). A NaN input kills the process | Code reading | Return status codes in the runtime; keep `die` only in host tooling | G08 |
| F-03 | S2 | `acc_bounds()` (lines 261–273) bounds inputs with 127, but its comment says "ANY int8 input" and `qinfer()` accepts −128. On all 20 fixture seeds the largest |acc| over all int8 inputs exceeds the bound (37,182 vs 37,071 across seeds; headline seed 34,276 vs 34,177) | VK-2 on five builds; Python INFO line. **No overflow results for this architecture**: validation caps |b| ≤ 2^30, so any accepted model stays ≤ 1,073,774,336 (layer 1) and ≤ 1,073,870,856 (layer 2), below 2,147,483,647 even with −128 | Bound with 128 on inputs, or reject −128 at the boundary, before the formula is reused for wider layers | G08, G09 |
| F-04 | INFO | For the 2-8-1 model the accumulator check in `validate_int8` (lines 397–399) cannot reject anything the 2^30 bias cap lets through. It becomes load-bearing for wider layers and then needs adversarial-scale tests | Same analytic figures as F-03 | Keep the check; add wide-layer tests when G09 starts | G09 |
| F-05 | S3 | Line 393 `q->lut[i] > Q_RANGE` can never be true for `int8_t`. GCC 13.3 warns (`-Wtype-limits`) under the file's own documented flags at -O0, -O2 and -O3, so a `-Werror` build fails | Build logs | Drop the comparison; keep `< -Q_RANGE`. LUT index 0 (a_q = −128) is never produced but is still validated | G04 |
| F-06 | S3 | `p_head`, `q_head`, `e_head` (lines 543–545) are assigned only if `cfg.headline_seed` lies in 1..`cfg.n_seeds`; this is not checked. GCC 13.3 at -O1 with sanitizers reports 4 × `-Wmaybe-uninitialized` | `evidence/O1_asan_ubsan.log` build | Fail loudly on an out-of-range headline seed | G04 |
| F-07 | INFO | Right shift of a negative signed value is implementation-defined (lines 175–178). Verified arithmetic on x86-64 GCC 13.3, and `requant_i8` equals a floor-division reference in 3,400,127 cases including INT32 and 2^62 corners. **Not verified on Xtensa** | VK-1, VK-3 | Keep the floor-division oracle in the tests; add a startup assertion on target | G04, G11 |
| F-08 | INFO | A CRC-repaired edit of a valid weight is accepted (the file says so). In fuzzing, 11,048 of 200,000 CRC-repaired INT8 mutants (5.5%) were accepted: all well-formed, byte-identical on re-encode, overflow-free, but semantically altered. CRC32 is not authentication | VK-4 | HMAC/signature layer | G25 |
| F-09 | INFO | Criterion E samples 4 + 21×21 points, while the declared domain has 128×128 quantized inputs. The exhaustive scan (fixture, 20 seeds) found 0 saturation events there. Reason: calibration uses the four corners and layer 1 is affine, so its range over [0,1]² equals its range at the corners, plus the 5% headroom. This holds for the declared domain only: inputs −127…−1 do saturate (133,446 events) | VK-2 | Strengthen E to the exhaustive scan once the original trainer is available | G06 |
| F-10 | INFO | Reproducibility: the three headline artifacts are bit-identical across -O0, -O1+ASan+UBSan, -O2, -O3 and -O2 `-march=native -ffp-contract=fast` (19 FMA instructions emitted vs 0 with contraction off). One host, fixture models: this does not prove FMA can never change a blob | E-7 | Keep `-ffp-contract=off` as the documented build | G34 |

## Limits of my checks

- Every number from the INT8 reference in this record is from **fixture** models. The fixture's own gradient was verified against finite differences (worst relative error 1.9e-8), which says nothing about the original trainer.
- Static analysis was limited to GCC's warnings and `-fanalyzer` (clang, cppcheck and clang-tidy are not installed).
- The Python cross-check shares my reading of the container layout with the C runner, so it catches arithmetic, UB and encoding errors, not a wrong layout spec.
- The repo's firmware and Android code were read at README level, not audited.

## Current HMNE 1.3 checkpoint

See [integration report](docs/HANDOFF_HMNE13_2026-12-22.md) and [Horizon source](https://github.com/Vice13th/Horizon/commit/ab8b486091106c10cda3f57261e16e800b23a035). Independent FP32 trainer: 20/20 physical trials, 2612 ms; INT8 unchanged. TCP repeated tests passed 3/3; BLE reconnect timeout remains open. Earlier CP003 status is historical.
