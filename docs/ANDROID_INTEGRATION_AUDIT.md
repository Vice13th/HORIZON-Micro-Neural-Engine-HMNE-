# W0-ANDROID — integration contract audit

Date: 2026-12-19. Owner: android-audit. Shared task: task-3. Status: source inspection only; recommendation, not implementation or qualification.

## Summary and smallest safe implementation seam

**Start with a pure typed v1 board-payload decoder beside the existing frame codec, consumed by the existing controller.** Its small interface should return a supported typed value, an unsupported-contract result, or a malformed result for CAPABILITIES and HEARTBEAT. It should own payload layout/version/length interpretation once, rather than make UI formatting the validator. This deep module hides compatibility knowledge behind one interface; the current firmware and legacy heartbeat are the two real variants. Keep the existing `MicrocontrollerTransport` seam and USB adapter. Do not introduce another generic transport wrapper, enable model inference, allocate command IDs, or build a training dashboard in this increment.

This is smaller and safer than immediately adding Wi-Fi/Bluetooth/model transfer or a full session state machine. **Transport-open, protocol-compatible, responsive, authenticated, and model-ready are distinct facts.** Typed metadata alone proves none of the latter three. A separate follow-up must establish explicit session readiness/correlation/timeouts/freshness before any deployment or training command can be enabled.

## Scope, receipts and mandatory reading

Allowed writes were limited to this report and [W0 evidence](../evidence/w0-android/README.md). No Appsource edits, Git mutation, Gradle invocation, target compile, hardware/ADB/serial access, credential inspection/output, or network access occurred. Source text was inspected using read/glob/grep tools. No tests were executed. A missing new evidence directory during discovery was expected; it was subsequently created through the allowed evidence writes.

All mandatory handoffs read:

- [Remote handoff](../../HANDOFF_REMOTE_2026-12-19.md#L13-L30).
- [Training handoff](../../HANDOFF_HMNE_TRAINING_2026-12-19.md#L9-L31).
- [Complete Android handoff](../../Appsource/docs/HANDOFF_COMPLETE_2026-12-13.md).
- [Fusion/Neural handoff](../../Appsource/docs/HANDOFF_FUSION_NEURAL_OBSERVATORY_2026-12-13.md).
- [GST handoff, including superseding addendum](../../Appsource/docs/HANDOFF_GST_WEEK_RESOLUTION_2026-12-13.md#L95-L106).
- [HMNE state](../PROJECT_STATE.md), [gate status](../GATE_STATUS.md), [known issues](../KNOWN_ISSUES.md).
- Also read the current [interface freeze](../INTERFACE_CONTRACTS.md) and relevant source/tests below.

Historical only: the latest complete Android handoff reports 821 total JVM tests, 818 passed / 3 skipped / zero failures, debug assembly and lint passed. Earlier GST counts (788 and 808) and earlier APK hashes are different historical receipts, not current execution. `:propagation-contract:test` was NO-SOURCE and must not be counted as a passed suite. The CP-001 firmware codec receipt reports eight host groups; this audit did not re-run them. Existing build directories or XML artifacts are not fresh evidence. No release, target, hardware or integration gate is advanced here.

## Verified legacy framing contract — preserve exactly

Source: [Kotlin codec](../../Appsource/app/src/main/kotlin/horizon/observatory/acquisition/microcontroller/MicrocontrollerProtocol.kt#L14-L86), [firmware IDs](../../Appsource/firmware/esp32-horizon-coprocessor/protocol/MessageTypes.h#L7-L24), [firmware sizes](../../Appsource/firmware/esp32-horizon-coprocessor/protocol/FrameCodec.h#L10-L23), [firmware codec](../../Appsource/firmware/esp32-horizon-coprocessor/protocol/FrameCodec.cpp#L90-L148).

| Item | Verified source contract |
|---|---|
| Version | 1; other frame versions rejected |
| Message identifiers | HELLO=1, CAPABILITIES=2, HEARTBEAT=3, PING=4, PONG=5, COMMAND=6, ACK=7, TELEMETRY=8, ERROR=9 |
| Header | 11 bytes: version u8 offset0; type u8 offset1; flags u8 offset2; sequence u16 LE offset3; payload length u16 LE offset5; device/host local millisecond field u32 LE offset7 |
| Bounds | Payload 0..128; decoded frame 13..141 bytes; maximum COBS bytes excluding delimiter 142; maximum wire bytes including delimiter 143 |
| Integrity/framing | CRC-16/CCITT-FALSE: init FFFF, polynomial1021, no reflection/final xor; CRC u16 LE after payload; COBS then 00 delimiter; known answer `123456789` ->29B1 |
| Flags | u8 carried through, no semantic flags currently defined or negotiated |
| Timestamp | u32 wrapping local milliseconds, not a shared wall clock or proof of synchronization |
| Sequence acceptance | First accepted; later unsigned16 delta must be 1..32767; duplicate0 and stale/half-range-or-greater rejected; wrap FFFF->0000 accepted |
| Stream recovery | Split/concatenated input supported; invalid COBS/CRC/version/type/length rejected; oversize nonzero run dropped until delimiter |

The decoder interface consumes COBS bytes **without** the delimiter; stream decoder consumes the delimiter. Current Kotlin buffer is 142 bytes; firmware stream buffer is 143, although `decodeFrame` itself rejects encoded lengths above142. Their overflow-counter threshold can therefore differ by one byte for malformed runs; valid wire-size compatibility is unchanged. Do not assert identical diagnostic counter values for every malformed byte stream without a dedicated parity test.

Shared golden PING: sequence1234, timestamp78563412, payload `41 00 42`, wire `03 01 04 04 34 12 03 06 12 34 56 78 41 04 42 51 3D 00`. Both [Kotlin golden test](../../Appsource/app/src/test/kotlin/horizon/observatory/acquisition/microcontroller/MicrocontrollerProtocolTest.kt#L18-L32) and [firmware golden test](../../Appsource/firmware/tests/host/FrameCodecTest.cpp#L83-L103) pin it. Preserve those bytes.

## Firmware behavior and typed payload layouts

Source: [sketch](../../Appsource/firmware/esp32-horizon-coprocessor/esp32-horizon-coprocessor.ino#L78-L158), [board settings](../../Appsource/firmware/esp32-horizon-coprocessor/config/BoardConfig.h#L11-L15).

- UART115200,8N1. HELLO resets the firmware host-command sequence tracker, accepts HELLO sequence, and echoes that sequence in CAPABILITIES. HELLO bypasses ordinary sequence rejection to resynchronize.
- PING echoes sequence and payload in PONG. COMMAND produces one-byte ERROR reason2. Duplicate/stale non-HELLO produces reason1. Other supported envelope types in the wrong direction produce reason3. ACK/TELEMETRY identifiers being declared does **not** establish implementations for deployment or training.
- Firmware does not enforce an authenticated session or even HELLO-before-PING; the uninitialized tracker accepts a first non-HELLO sequence. Do not invent a firmware session guarantee from the host workflow.
- HEARTBEAT interval5000ms, independent u16 sequence increment (including wrap to0). It is not reset by HELLO; only the firmware command tracker is. Android correctly has separate heartbeat and response trackers.
- CAPABILITIES firmware1.0 is **exactly17 bytes**: protocolu8@0, fwMajoru8@1, fwMinoru8@2, revisionu8@3, cpuMHzu16LE@4, flashBytesu32LE@6, AP-enabledu8@10, IPv4four bytes@11..14, maxPayloadu8@15 (=128), stationsu8@16. Chip revision/CPU/flash are reported fields, not independent board identity/measurements.
- HEARTBEAT legacy is5 bytes: uptimeu32LE@0, stationsu8@4. Current is13 bytes: same prefix plus freeHeapu32LE@5 and minimumFreeHeapu32LE@9. A known5-byte legacy value carries **no heap evidence**. A13-byte health value is valid only when minimum<=current. Other lengths require explicit unsupported/malformed treatment, not silent health interpretation.

## Existing Android transport/controller state and limitations

Sources: [transport interface](../../Appsource/app/src/main/kotlin/horizon/observatory/acquisition/microcontroller/MicrocontrollerTransport.kt#L6-L27), [USB adapter](../../Appsource/app/src/main/kotlin/horizon/observatory/acquisition/microcontroller/UsbSerialTransport.kt), [controller](../../Appsource/app/src/main/kotlin/horizon/observatory/acquisition/microcontroller/MicrocontrollerController.kt), [screen ownership](../../Appsource/app/src/main/kotlin/horizon/observatory/ui/MicrocontrollerControlScreen.kt#L42-L68).

- Interface exposes StateFlow transport state, dropped-chunk count, incoming byte Flow, enumeration/connect/write/disconnect/close. Existing production adapter is USB only; existing test fake provides a deterministic alternate adapter. Device identity carries USB VID/PID, so it is not yet a suitable public wireless-device identity without deliberate migration.
- Supported enumeration is VID10C4/PIDEA60, CP21xx driver, first port. Optional USB-host manifest means standalone app use must continue without a board. Per-device permission timeout60s; read buffer256/read timeout250ms; incoming queue64 DROP_OLDEST with drop accounting; writes serialized, timeout1000ms, maximum143 bytes. Do not turn these into unbounded buffers for model transfer.
- `connected` is copied from transport state. Current strings describe permission/open/read/write states, not an enum protocol session. `connect` resets decoder/response tracker/heartbeat tracker and host sequence1, opens then sends HELLO. Host TX wraps FFFF->1. Read-only PING remains diagnostic.
- Controller CAPABILITIES formatter accepts **>=17 bytes** and merely displays protocol/fw/maxPayload; it does not enforce compatibility. Heartbeat decoder accepts **>=13 bytes**, and all shorter values fall back to a generic connected-heartbeat label, including malformed ones. Unknown extended layouts can currently be interpreted as the known prefix.
- PONG is displayed but not correlated with an outstanding PING or compared with its expected bytes. There is no HELLO timeout, PONG timeout, heartbeat freshness/loss deadline, authenticated state, transfer state, reconnect generation or boot identifier.
- Disconnect clears connected/status/boardInfo, but not heap/lastPing/terminal. Reconnect resets trackers but not those prior UI values. Legacy heartbeat intentionally retains previous heap fields in the current test. Thus displayed heap can be historical, not current-session evidence. Preserve behavior in the smallest parser increment, label this risk, and address epoch/freshness separately before readiness is used for commands.
- Controller `sendPing` has no readiness guard; UI only gates it on transport-connected. A failed HELLO write can leave an opened adapter requiring cleanup review. Sequence/counter mutation and simultaneous lifecycle/send calls need explicit serialized ownership before adding parallel commands/retries. These are inspection findings, not executed reproductions.
- Architecture prose says composition root owns wiring; actual microcontroller screen constructs USB/controller with `remember`, closes on disposal, and is screen-lifetime. Do not promise foreground/background training continuity from current wiring.
- Preserve bounded diagnostics/no raw serial payloads or USB identifiers in exported events, 4MiB retention, redaction and bounded terminal6000 chars. The live terminal intentionally has a bounded raw hex preview; this is distinct from persisted diagnostic export. Sources: [recorder](../../Appsource/app/src/main/kotlin/horizon/observatory/acquisition/microcontroller/MicrocontrollerDiagnosticsRecorder.kt#L9-L47), [controller terminal](../../Appsource/app/src/main/kotlin/horizon/observatory/acquisition/microcontroller/MicrocontrollerController.kt#L70-L79).

## Wi-Fi, Bluetooth and authentication — explicitly missing integration

- Firmware SoftAP exists only behind a local build-time password and is off without one. The [SoftAP startup](../../Appsource/firmware/esp32-horizon-coprocessor/esp32-horizon-coprocessor.ino#L40-L56) is **not a transport listener**: all actual frames read/write Serial. No Wi-Fi command server/socket/channel exists in the inspected firmware, nor a Wi-Fi `MicrocontrollerTransport` adapter in the app. No credential files were opened.
- Android [Wi-Fi observation source](../../Appsource/app/src/main/kotlin/horizon/observatory/acquisition/wifi/WifiScanObservationSource.kt#L31-L36) and [BLE observation source](../../Appsource/app/src/main/kotlin/horizon/observatory/acquisition/bluetooth/BleScanObservationSource.kt#L32-L37) collect explicit scan observations. They are not ESP32 discovery/pairing/connection/command transports. BLE intentionally omits addresses/names/service UUIDs/payload bytes. Firmware has no Bluetooth implementation in the inspected source. Windows serial-port detection in a handoff proves neither a radio transport nor board identity.
- [Manifest permissions](../../Appsource/app/src/main/AndroidManifest.xml#L5-L21) include Internet/Wi-Fi/Bluetooth/USB declarations, but permissions do not implement or qualify those links. Wireless permissions/pairing/endpoint lifecycle/MTU handling and device-specific acceptance remain unverified.
- CRC16 framing and model CRC32/hash identity are not authentication. Current board frames contain no authenticated session identity, authorization, freshness token or authenticated model manifest. A SoftAP password is network access control, not end-to-end command/model authorization. Do not reuse it as a model signing secret. Future authentication should integrate an established reviewed library/protocol and provisioning/trust/rollback policy in a separately scoped defensive design. No cryptographic implementation or attack work was performed.
- Future HNN8 transfer cannot fit one frame: historical356-byte INT8 blob requires at least3 frames even before transfer metadata/authentication overhead. No chunk IDs, transfer IDs, lengths/hashes, ACK/retry/timeout/cancel, bounded reassembly, atomic validation/activation or A/B rollback currently exist. Avoid claiming ACK identifier7 alone provides these semantics.

## Neural Lab / Fusion / GNSS contracts to preserve

Sources: [import contracts](../../Appsource/neural-lab-contracts/src/main/kotlin/horizon/neurallab/contracts/GnssLoggerImportModels.kt#L40-L53), [parser limits](../../Appsource/neural-lab/src/main/kotlin/horizon/neurallab/importer/GnssLoggerRawCsvParser.kt#L35-L48), [intake UI](../../Appsource/neural-lab/src/main/kotlin/horizon/neurallab/ui/NeuralLabScreen.kt#L26-L54), [route registry](../../Appsource/app/src/main/kotlin/horizon/observatory/ui/navigation/AppSectionRegistry.kt#L14-L51), [tensor](../../Appsource/app/src/main/kotlin/horizon/observatory/analysis/ml/FusionDecisionTensor.kt), [ML policy](../../Appsource/app/src/main/kotlin/horizon/observatory/analysis/ml/GnssMlPolicy.kt), [Fusion connection](../../Appsource/app/src/main/kotlin/horizon/observatory/analysis/fusion/FusionConnectionController.kt#L5-L34).

1. Neural Lab is **not empty** in current source; CP-001's build-file-only statement is stale. It supplies local GNSSLogger CSV parsing/contracts and the intake panel. Neural route16 maps into Fusion12, not a new board-dependent screen.
2. Import is explicit user selection, aggregate-only; no retained URI/raw rows or injection into live Fusion. Limits10MiB,200000 Raw rows,64KiB/line,20 issue samples. Caller owns stream. No dataset training/deployment is authorized by import.
3. `horizon-fusion-decision/1` is eight channels: fresh/trusted finite medians for GNSS C/N0[0,60], pseudorange rate[-1000,1000], fix accuracy[0,1000], speed[0,100], cellular RSRP[-140,-40], Wi-Fi/BLE RSSI[-100,-20], then fresh-source fraction. Clip/scale0..1, fixed order, missing-mask and canonical feature-spec SHA256 must remain stable. Eight-channel Fusion projection is not the two-input XOR model; no implicit mapping is valid.
4. Decisions remain rule-based ABSTAINED/REVIEW_REQUIRED/NO_RULE_TRIGGERED; no-rule is not normality. Status remains UNAVAILABLE_NO_VALIDATED_RUNTIME_OR_MODEL, inference=false, correction=false. The `GnssMlInferencePort` is a future numerical prediction seam, **not** a board management/training transport seam. Do not force XOR output into NLOS-probability/pseudorange-correction fields.
5. ML modes OFF/SHADOW/ACTIVE: OFF preserves legacy; SHADOW never changes selected value. Model identity/feature identity/shape/finiteness/missing mask/uncertainty/confidence guards and fail-closed fallback must remain. Model identity strings alone do not establish authenticated asset loading.
6. Fusion is operator-controlled in-process immutable committed-window analysis, not an ESP32 connection. Its states STANDALONE/CONNECTED/DISCONNECTED/DEGRADED and restart-as-DEGRADED requirement remain independent of board presence. Topology display12-edge bound, separate UI/engine omitted counts, complete committed evidence/export, Fusion archive schemav3, Roomv7 and no managed PSDS requests must remain unchanged.
7. GNSS/GST raw diagnostics, explicit epoch provenance, abstentions, time-scale/uncertainty gates and no-live-qualified-PVT claims must not be weakened by a board handshake or model demo. Physical board availability must never become a dependency for phone-native acquisition/persistence/export.

## Bounded next implementation task: W1-ANDROID-PAYLOADS

**Require lead approval/new source-write scope; do not implement under W0.**

Implementation scope: add a pure Kotlin `MicrocontrollerPayloadDecoder` module in the existing microcontroller package and a focused test class; consume typed results in controller formatting/health projection, with no change to envelope codec, transport interface/USB adapter, firmware, manifest, navigation, Fusion, persistence, training or model assets. Return results rather than throw for untrusted payloads. Keep unknown versions/layouts explicit; never infer supported capabilities from a prefix. No new dependencies or wire message IDs.

Interface behavior:

- CAPABILITIES: exact17 bytes; protocol1, known firmware1.0, advertised payload128 required for Supported. Preserve arbitrary chip revision/CPU/flash/IP reported fields without inventing hardware qualification. Unknown firmware/protocol/payload contract returns Unsupported, not a usable board capability. AP flag must be a defined0/1; invalid boolean is Malformed. Station count is reported, not evidence of a functional command link.
- HEARTBEAT: exact5 yields Legacy(uptime,stations) with no heap; exact13 yields Health only when minimum<=current; all other lengths or invalid relation return Malformed/Unsupported with no health. Use unsigned decoding into Long for u32 values.
- Keep `connected` explicitly transport-level; typed payload support must not imply ready/authenticated. Keep existing historical heap retention for a legacy heartbeat for this bounded increment; add no new model/command enablement. Unsupported/malformed payloads must not overwrite prior valid typed board/heap data or appear as newly supported health; show an explicit non-success status. Do not log raw payloads.

### Exact planned tests (not written/run)

New `horizon.observatory.acquisition.microcontroller.MicrocontrollerPayloadDecoderTest`:

1. `capabilitiesFirmware10DecodesExact17ByteLayout` — all offsets and LE fields incl128, chip/AP/IP/stations.
2. `capabilitiesRejectsEveryNon17LengthWithinEnvelope` — lengths0..128 excluding17.
3. `capabilitiesReportsUnsupportedProtocolFirmwareAndPayloadLimit` — protocol0/2, major0/2, minor1, limit0/127/129; no Supported result.
4. `capabilitiesRejectsUndefinedApFlag` — values2/255.
5. `heartbeatLegacy5HasNoHeapMetrics` — full u32 uptime.
6. `heartbeatHealth13DecodesUnsignedCounters` — zero, equal min/free and high-bit u32 values (80000000/FFFFFFFF where valid).
7. `heartbeatRejectsEveryLengthOtherThan5And13WithinEnvelope`.
8. `heartbeatRejectsMinimumGreaterThanCurrent` — result contains no usable health.
9. `decoderDoesNotMutateInputOrRetainMutablePayload` — mutate source after result and verify scalar/immutable fields unaffected.

Extend `MicrocontrollerControllerTest`:

10. `unsupportedCapabilitiesNeverReplaceSupportedBoardInfo`.
11. `malformedHeartbeatNeverReplacesValidatedHeapMetrics`.
12. `payloadValidationDoesNotPromoteTransportToAuthenticatedOrModelReady` — retain transport-only connected semantics, no new commands emitted.
13. Preserve existing `extendedHeartbeatExposesHeapHealthAndLegacyHeartbeatRemainsAccepted` legacy-retention behavior and all existing HELLO/PING/sequence/disconnect tests.

Add protocol boundary coverage if not already present: roundtrip payload128 with zero/nonzero patterns; reject payload129; stream split at every byte and concat/recovery; half-range delta32767 accepted/32768 rejected; independent heartbeat/response sequence interleaving. These can be a separate codec-test-only change if keeping W1 minimal is preferred.

### Commands for the lead to schedule (NOT executed by this audit)

Working directory `D:\HorizonBorn\Appsource`; no parallel Gradle jobs:

```powershell
.\gradlew.bat :app:testPrimaryDebugUnitTest --tests 'horizon.observatory.acquisition.microcontroller.*' --no-daemon --max-workers=1 --no-parallel --console=plain
.\gradlew.bat :app:testPrimaryDebugUnitTest --tests 'horizon.observatory.analysis.ml.FusionDecisionTensorTest' --tests 'horizon.observatory.analysis.ml.GnssMlPolicyTest' --tests 'horizon.observatory.analysis.fusion.FusionConnectionControllerTest' --tests 'horizon.observatory.analysis.fusion.FusionDashboardPanelModelsTest' --tests 'horizon.observatory.ui.navigation.AppSectionRegistryTest' :neural-lab-contracts:test :neural-lab:testDebugUnitTest --no-daemon --max-workers=1 --no-parallel --console=plain
.\gradlew.bat :app:testPrimaryDebugUnitTest :propagation-contract:test :orbitcore-bridge:testDebugUnitTest :neural-lab-contracts:test :neural-lab:testDebugUnitTest --no-daemon --max-workers=1 --no-parallel --console=plain
.\gradlew.bat :app:assemblePrimaryDebug :app:lintPrimaryDebug --no-daemon --max-workers=1 --no-parallel --console=plain
```

Record actual task outcomes/JUnit executed/passed/skipped/failure/error totals and artifact source identity, not handoff counts. Unchanged firmware needs no target build in W1; no connected test or hardware probe belongs to this source-only increment. A lead-scheduled independent C++ host golden re-run can use its available compiler with the existing [host test](../../Appsource/firmware/tests/host/FrameCodecTest.cpp) and [codec](../../Appsource/firmware/esp32-horizon-coprocessor/protocol/FrameCodec.cpp), but no compiler/toolchain was assumed here.

## Risks, blockers and next ordering

- W0 itself completed without implementation blockers. W1 needs explicit Appsource write authorization and the lead's exclusive Gradle schedule; absence of those is intentional task scope, not a failed technical test.
- Runtime/model deployment remains blocked on qualified numerical/model container work, agreed versioned bounded transfer/authentication, session readiness, target/board identity/resource measurements and hardware acceptance. Do not require resolving those to write the pure parser.
- Do not mark CP-001's original-trainer/hardware/toolchain blockers resolved from this Android audit; other workstreams may establish new evidence independently.
- After parser: separately implement a serialized session module with explicit transport-open/handshaking/compatible/degraded/disconnected states; correlate HELLO/PONG to outstanding requests, inject clock/timeouts, bound outstanding work, reset per-connection evidence and handle stale data/loss/cancellation/reconnect/sequence wrap. Do not automatically retry side-effecting commands. Define authenticated readiness separately with reviewed trust provisioning.
- Only then choose one transport increment (USB qualification first), then defensive authenticated bounded model-transfer/atomic activation; Wi-Fi and Bluetooth each require a concrete adapter and firmware endpoint design, not just a UI transport selector. Neural Lab registry/training controls are later, separately permissioned and evidence-gated.

## Evidence, hashes and rollback

[Evidence receipt and exact attempted hash command](../evidence/w0-android/README.md), [hash script](../evidence/w0-android/record-hashes.ps1). **Artifact/source hashes unavailable:** the command failed at its first CSV output with a sandbox workspace-write access denial (exit1); no successful fingerprint artifact is claimed. Approvals are unavailable; no escalation, retry, alternative output workaround or permission changes were attempted. The lead must handle fingerprint collection from its authorized context. No immutable Git snapshot is claimed.

Rollback after lead review: remove only this newly created report and files recorded as W0-owned in the evidence receipt; remove its directory only if empty. Do not delete any Appsource file, other teammate evidence, historical artifacts or shared documents. No deletion was executed.
