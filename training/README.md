## P0 training and wireless checkpoint â€” 2026-12-22
User-selected Hive path D:\HorizonBorn\HORIZON-Micro-Neural-Engine-HMNE\training (outside Git). Independent XOR 2-4-1 FP32 benchmark. Missing original trainer remains open. Existing HNN8 2-8-1 unchanged. Host Linux g++ verified 20/20 seeds, 340 gradient comparisons, maximum absolute error 2.71e-8. ASan/UBSan matched, leak detection disabled due to ptrace. SHA256 matched Hive sources. Standalone ESP32 build passed at 292909 bytes flash and 23304 bytes globals. No hardware training run. Live serial CP003 on deployed 1.2 passed (234476 free heap, 223524 minimum).
Hive Appsource feature/independent-wireless local changes only. Separate TCP firmware build 968249 flash / 50344 globals. Nonblocking send, HELLO timeout 5s and valid input timeout 30s. Android diagnostic BoardTcpProbe loopback 7 tests. Fusion validation 9 tests. ZIP caps 9 MiB input, 4 MiB per entry, 8 MiB total decoded, seven expected names. Oversized exports can still be produced and rejected on validation. App module Gradle build successful with reused tasks. XML 831 tests, 828 passed, 3 SGP4 skipped. APK SHA256 aab1f6b4b854acd4d803b22360b26691b0fee405ef18fd05e6c05d41449cbb04. No new installation, flash or publication.
Next integrate bounded trainer as an opt-in bench in a separate firmware build preserving serial inference and networking. Measure live convergence, heap, stack, cancel and timeouts. Extend Android probe with lifecycle, network selection, auth and BLE before wireless HIL. GNSS timestamps and independent DR field evidence still open.

## Reproduction
From training on Linux with g++ and assertions enabled
    g++ -std=c++17 -Wall -Wextra -Werror -O2 verify.cpp -o check && ./check
    g++ -std=c++17 -O1 -fsanitize=address,undefined -no-pie verify.cpp -o san
    ASAN_OPTIONS=detect_leaks=0 UBSAN_OPTIONS=halt_on_error=1 ./san
On Hive Arduino ESP32 4.0.0
    arduino-cli compile --fqbn esp32:esp32:esp32:PartitionScheme=default xor_fp32

Do not upload this standalone sketch over the integrated firmware. The sketch runs 20 seeds, full batch SGD at 0.1, at most 8 epochs per slice, 10000 updates or 30 seconds per seed. Serial 115200, q cancels. State codes 1 pass, 2 limit, 3 invalid, 4 cancelled. Require 4/4 classes and BCE below 0.05. Host finite differences use step 1e-5 and absolute tolerance 1e-5 or relative 1e-3. Test duplicate runs and invalid state. No generalization claim.

Host SHA256
    4479c0297149451261f20a06f1534697385e0e7504a2a0d2b1f34489afc95528  verify.cpp
    2fc1f7257bcf8c2be3a337c722f39d2c4d9057dcca49cc6ebdcd717a50b57658  xor_fp32/trainer.h

Integrated physical training supersedes the standalone baseline: see ../docs/HANDOFF_HMNE13_2026-12-22.md.
