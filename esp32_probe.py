#!/usr/bin/env python3
"""
HMNE G02 probe: read-only link and resource probe for the Horizon ESP32 coprocessor (protocol v1).

What it does, and nothing else: opens the serial port, sends HELLO, then a few PINGs, then only LISTENS for
HEARTBEAT frames. It never sends COMMAND, never writes flash and never intentionally resets the chip. Opening a port
can still reset boards whose DTR/RTS lines are wired to EN/IO0; this probe cannot guarantee that the reset is harmless.

Everything the firmware does not report is listed under "unavailable" with the reason; nothing is guessed.

Usage
  python esp32_probe.py --port COM5 [--baud 115200] [--heartbeats 3] [--timeout 20] [--pings 5] [--json probe.json]
  python esp32_probe.py --selftest            # no hardware: codec known answers + an in-memory fake device

Needs Python 3.8+ and, for real ports only, pyserial (pip install pyserial).

Wire format (read from firmware/esp32-horizon-coprocessor/protocol/FrameCodec.cpp, repo commit 73ffec3):
  raw   = header(11) + payload(0..128) + CRC16
  header= u8 version(=1), u8 type(1..9), u8 flags, u16 sequence, u16 payload length, u32 device-ms   (little-endian)
  CRC16 = CRC-16/CCITT-FALSE over header+payload, appended little-endian
  frame = COBS(raw) + 0x00
The codec below mirrors that C++ code; codec_crosscheck.py differential-tests it against the repo's own FrameCodec.
"""
import argparse
import datetime
import json
import math
import os
import platform
import statistics
import struct
import sys
import time

PROTOCOL_VERSION = 1
HEADER_BYTES, CRC_BYTES, MAX_PAYLOAD = 11, 2, 128
MAX_SERIAL_READ_BYTES = 4096
MAX_HEARTBEATS, MAX_PINGS = 100, 20
MAX_TIMEOUT_SECONDS, HELLO_REPLY_TIMEOUT_SECONDS, PING_REPLY_TIMEOUT_SECONDS = 120.0, 2.0, 2.0
MAX_DECODED = HEADER_BYTES + MAX_PAYLOAD + CRC_BYTES  # 141  (kMaxDecodedFrameBytes)
MAX_ENCODED = MAX_DECODED + 2                          # 143  (kMaxEncodedFrameBytes)
T_HELLO, T_CAPABILITIES, T_HEARTBEAT, T_PING, T_PONG, T_COMMAND, T_ACK, T_TELEMETRY, T_ERROR = range(1, 10)
TYPE_NAMES = {1: "HELLO", 2: "CAPABILITIES", 3: "HEARTBEAT", 4: "PING", 5: "PONG", 6: "COMMAND", 7: "ACK",
              8: "TELEMETRY", 9: "ERROR"}


# ----------------------------------------------------------------------------------------------- codec
class Frame:
    __slots__ = ("version", "type", "flags", "sequence", "timestamp_ms", "payload")

    def __init__(self, ftype, sequence, payload=b"", timestamp_ms=0, flags=0, version=PROTOCOL_VERSION):
        self.version, self.type, self.flags = version, ftype, flags
        self.sequence, self.timestamp_ms, self.payload = sequence, timestamp_ms, bytes(payload)

    def key(self):
        return (self.version, self.type, self.flags, self.sequence, self.timestamp_ms, self.payload)


def crc16_ccitt_false(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def cobs_encode(data):
    """Same algorithm as cobsEncode() in FrameCodec.cpp (start a new block after 254 non-zero bytes)."""
    out = bytearray([0])
    code_idx, code = 0, 1
    for b in data:
        if b == 0:
            out[code_idx] = code
            code_idx = len(out)
            out.append(0)
            code = 1
        else:
            out.append(b)
            code += 1
            if code == 0xFF:
                out[code_idx] = code
                code_idx = len(out)
                out.append(0)
                code = 1
    out[code_idx] = code
    return bytes(out)


def cobs_decode(data, capacity):
    """Same acceptance rules as cobsDecode() in FrameCodec.cpp, including the output-capacity limit."""
    if not data:
        return None
    out, i, n = bytearray(), 0, len(data)
    while i < n:
        code = data[i]
        i += 1
        if code == 0:
            return None
        copy = code - 1
        if i + copy > n or len(out) + copy > capacity:
            return None
        out += data[i:i + copy]
        i += copy
        if code != 0xFF and i < n:
            if len(out) >= capacity:
                return None
            out.append(0)
    return bytes(out)


def encode_frame(ftype, sequence, payload=b"", timestamp_ms=0, flags=0, version=PROTOCOL_VERSION):
    """Returns COBS(raw) + 0x00. Raises ValueError exactly where encodeFrame() returns false."""
    if version != PROTOCOL_VERSION or not 1 <= ftype <= 9 or len(payload) > MAX_PAYLOAD:
        raise ValueError("frame not encodable")
    raw = struct.pack("<BBBHHI", version, ftype, flags, sequence & 0xFFFF, len(payload), timestamp_ms & 0xFFFFFFFF)
    raw += bytes(payload)
    raw += struct.pack("<H", crc16_ccitt_false(raw))
    return cobs_encode(raw) + b"\x00"


def decode_frame(encoded):
    """encoded = COBS bytes WITHOUT the 0x00 delimiter. Returns a Frame or None (decodeFrame() acceptance rules)."""
    if not encoded or len(encoded) > MAX_ENCODED - 1:
        return None
    raw = cobs_decode(encoded, MAX_DECODED)
    if raw is None or len(raw) < HEADER_BYTES + CRC_BYTES:
        return None
    if raw[0] != PROTOCOL_VERSION or not 1 <= raw[1] <= 9:
        return None
    (plen,) = struct.unpack_from("<H", raw, 5)
    if plen > MAX_PAYLOAD or len(raw) != HEADER_BYTES + plen + CRC_BYTES:
        return None
    (received,) = struct.unpack_from("<H", raw, len(raw) - CRC_BYTES)
    if crc16_ccitt_false(raw[:-CRC_BYTES]) != received:
        return None
    version, ftype, flags, sequence, _plen, ts = struct.unpack_from("<BBBHHI", raw, 0)
    return Frame(ftype, sequence, raw[HEADER_BYTES:HEADER_BYTES + plen], ts, flags, version)


class FrameStreamDecoder:
    """Byte-at-a-time state machine, mirroring FrameStreamDecoder::feed() (drop-until-delimiter on overflow)."""

    def __init__(self):
        self.buf, self.dropping, self.invalid, self.overflow = bytearray(), False, 0, 0

    def feed(self, value):
        if value == 0:
            if self.dropping:
                self.dropping = False
                self.buf.clear()
                return None
            if not self.buf:
                return None
            frame = decode_frame(bytes(self.buf))
            self.buf.clear()
            if frame is None:
                self.invalid += 1
            return frame
        if self.dropping:
            return None
        if len(self.buf) >= MAX_ENCODED:
            self.buf.clear()
            self.dropping = True
            self.overflow += 1
            return None
        self.buf.append(value)
        return None


class SequenceTracker:
    """Mirrors SequenceTracker::accept(): strictly increasing modulo 2^16, forward window 1..0x7FFF."""

    def __init__(self):
        self.initialized, self.last = False, 0

    def reset(self):
        self.initialized, self.last = False, 0

    def accept(self, sequence):
        if not self.initialized:
            self.initialized, self.last = True, sequence
            return True
        delta = (sequence - self.last) & 0xFFFF
        if delta == 0 or delta >= 0x8000:
            return False
        self.last = sequence
        return True


# ----------------------------------------------------------------------------------------------- payloads
class PayloadError(ValueError):
    """Untrusted board payload is malformed or outside the supported wire contract."""


class UnsupportedPayload(PayloadError):
    """Payload is structurally valid but names an unsupported protocol/firmware variant."""


def parse_capabilities(p):
    """Parse only the exact firmware-1.0/1.2/1.3 CAPABILITIES contract (17 bytes)."""
    if not isinstance(p, (bytes, bytearray, memoryview)):
        raise PayloadError("CAPABILITIES payload must be bytes")
    if len(p) != 17:
        raise PayloadError(f"CAPABILITIES length {len(p)}; expected exactly 17")
    protocol_version, fw_major, fw_minor = p[0], p[1], p[2]
    if protocol_version != PROTOCOL_VERSION:
        raise UnsupportedPayload(f"unsupported protocol version {protocol_version}")
    if (fw_major, fw_minor) not in ((1, 0), (1, 2), (1, 3)):
        raise UnsupportedPayload(f"unsupported firmware {fw_major}.{fw_minor}")
    if p[10] not in (0, 1):
        raise PayloadError(f"invalid Wi-Fi AP enabled flag {p[10]}")
    if p[15] != MAX_PAYLOAD:
        raise UnsupportedPayload(f"unsupported advertised maximum payload {p[15]}")

    out = {
        "protocol_version": protocol_version,
        "firmware_version": f"{fw_major}.{fw_minor}",
        "chip_revision_byte": p[3],
        "cpu_freq_mhz": struct.unpack_from("<H", p, 4)[0],
        "flash_size_bytes": struct.unpack_from("<I", p, 6)[0],
        "wifi_ap_started": bool(p[10]),
        "max_payload_bytes": p[15],
        "wifi_ap_stations": p[16],
    }
    if p[10]:
        out["wifi_ap_ip"] = ".".join(str(x) for x in p[11:15])
    return out


def parse_heartbeat(p):
    """Parse the exact legacy 5-byte or current health 13-byte heartbeat form."""
    if not isinstance(p, (bytes, bytearray, memoryview)):
        raise PayloadError("HEARTBEAT payload must be bytes")
    if len(p) not in (5, 13):
        raise PayloadError(f"HEARTBEAT length {len(p)}; expected 5 or 13")
    out = {
        "uptime_ms": struct.unpack_from("<I", p, 0)[0],
        "ap_stations": p[4],
        "format": "legacy" if len(p) == 5 else "health",
    }
    if len(p) == 13:
        free_heap, min_free_heap = struct.unpack_from("<II", p, 5)
        if min_free_heap > free_heap:
            raise PayloadError(f"invalid heap relation: minimum {min_free_heap} exceeds current {free_heap}")
        out["free_heap_bytes"] = free_heap
        out["min_free_heap_bytes"] = min_free_heap
    return out


# ----------------------------------------------------------------------------------------------- transports
class SerialLink:
    is_simulated = False

    def __init__(self, port, baud):
        try:
            import serial  # pyserial
        except ImportError:
            sys.exit("pyserial is required for real ports:  pip install pyserial")
        self.ser = serial.Serial()
        self.ser.port, self.ser.baudrate = port, baud
        self.ser.bytesize, self.ser.parity, self.ser.stopbits = 8, "N", 1
        self.ser.timeout, self.ser.write_timeout = 0.05, 2
        self.ser.dtr = False  # set before open() so this tool does not raise the control lines itself
        self.ser.rts = False
        self.ser.open()

    def write(self, data):
        self.ser.write(data)
        self.ser.flush()

    def read_some(self):
        first = self.ser.read(1)  # waits at most the 50 ms timeout, returns as soon as one byte is there
        if not first:
            return b""
        # Never allow a noisy/misconfigured serial endpoint to turn one poll into an
        # unbounded allocation. Keep read_some() within the contract's 4096-byte cap.
        waiting = min(max(0, self.ser.in_waiting), MAX_SERIAL_READ_BYTES - len(first))
        return first + (self.ser.read(waiting) if waiting else b"")

    def close(self):
        self.ser.close()


class FakeDevice:
    """In-memory stand-in for documented sketch behaviour; never hardware evidence."""
    is_simulated = True

    def __init__(self, heartbeats=5, chip_revision_byte=45, burst=False):
        self.decoder, self.tracker, self.out = FrameStreamDecoder(), SequenceTracker(), bytearray()
        self.hb_left, self.hb_seq, self.uptime, self.rev = heartbeats, 1, 4000, chip_revision_byte
        self.burst = burst  # True: after HELLO, queue CAPABILITIES and every heartbeat at once (one big read)

    def _heartbeat(self):
        self.hb_left -= 1
        self.uptime += 1000
        hb = struct.pack("<IBII", self.uptime, 0, 210000 - 100 * self.hb_seq, 198000)
        self._send(T_HEARTBEAT, self.hb_seq, hb)
        self.hb_seq += 1

    def _send(self, ftype, seq, payload=b""):
        self.out += encode_frame(ftype, seq, payload, self.uptime)

    def write(self, data):
        for b in data:
            f = self.decoder.feed(b)
            if f is None:
                continue
            if f.type == T_HELLO:
                self.tracker.reset()
                self.tracker.accept(f.sequence)
                cap = bytearray(17)
                cap[0], cap[1], cap[2], cap[3] = PROTOCOL_VERSION, 1, 0, self.rev & 0xFF
                struct.pack_into("<H", cap, 4, 240)
                struct.pack_into("<I", cap, 6, 4 * 1024 * 1024)
                cap[15] = MAX_PAYLOAD
                self._send(T_CAPABILITIES, f.sequence, bytes(cap))
                while self.burst and self.hb_left > 0:
                    self._heartbeat()
            elif not self.tracker.accept(f.sequence):
                self._send(T_ERROR, f.sequence, bytes([1]))
            elif f.type == T_PING:
                self._send(T_PONG, f.sequence, f.payload)
            elif f.type == T_COMMAND:
                self._send(T_ERROR, f.sequence, bytes([2]))
            else:
                self._send(T_ERROR, f.sequence, bytes([3]))

    def read_some(self):
        if not self.out and self.hb_left > 0 and not self.burst:
            self._heartbeat()
        size = 4096 if self.burst else 48
        chunk = bytes(self.out[:size])
        del self.out[:size]
        return chunk

    def close(self):
        pass


# ----------------------------------------------------------------------------------------------- probe
UNAVAILABLE = {
    "chip_model": "not reported by firmware 1.0/1.2/1.3 (esptool chip_id, or ESP.getChipModel() in a future CAPABILITIES)",
    "chip_revision_full": "the firmware sends only the low 8 bits of ESP.getChipRevision() (see notes)",
    "psram": "not reported",
    "largest_free_heap_block": "not reported (firmware sends total free heap only)",
    "dma_capable_heap": "not reported",
    "stack_high_water_marks": "not reported",
    "reset_reason": "not reported",
    "sdk_idf_version": "not reported",
    "partition_table": "not reported (flash_size_bytes is the chip's nominal size, not the partition layout)",
    "cpu_utilization": "not reported",
    "temperature": "not reported; no sensor data is available through this protocol",
    "energy_power": "not reported; no measurement path exists",
}

NOTES = [
    "chip_revision_byte is (uint8_t)ESP.getChipRevision(). In current Arduino-ESP32 and ESP-IDF sources that value "
    "is uint16 in format MXX (major*100 + minor, e.g. 301 for v3.1), so revisions >= 3.00 are truncated "
    "(301 -> 45). Cross-check with: python -m esptool --port <PORT> chip_id  (sources fetched 2026-12-14, master "
    "branches; the core version actually used by the build is unknown).",
    "flash_size_bytes comes from ESP.getFlashChipSize(), derived from the JEDEC capacity byte of the flash chip, "
    "not from the partition table.",
    "free_heap_bytes is the total free heap, not the largest allocatable block.",
    "Round-trip times are measured on the host and include USB-UART bridge and OS latency.",
]


def validate_probe_parameters(heartbeats, timeout_s, pings):
    """Reject unsafe or nonsensical probe settings before any transport I/O."""
    if type(heartbeats) is not int or not 1 <= heartbeats <= MAX_HEARTBEATS:
        raise ValueError(f"heartbeats must be an integer in 1..{MAX_HEARTBEATS}")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
        raise ValueError(f"timeout_s must be a finite number in (0, {MAX_TIMEOUT_SECONDS:g}]")
    try:
        timeout_value = float(timeout_s)
    except (OverflowError, ValueError):
        raise ValueError(f"timeout_s must be a finite number in (0, {MAX_TIMEOUT_SECONDS:g}]")
    if not math.isfinite(timeout_value) or not 0 < timeout_value <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"timeout_s must be a finite number in (0, {MAX_TIMEOUT_SECONDS:g}]")
    if type(pings) is not int or not 0 <= pings <= MAX_PINGS:
        raise ValueError(f"pings must be an integer in 0..{MAX_PINGS}")


def run_probe(link, heartbeats=3, timeout_s=20.0, pings=5, log=print, monotonic=None, sleeper=None):
    """Run the bounded read-only probe. Injected clock/sleeper keep timeout tests deterministic."""
    validate_probe_parameters(heartbeats, timeout_s, pings)
    # Defend the callable seam as well as the real serial adapter: never consume an
    # oversized returned chunk and never allow it to allocate/retain an unbounded frame.
    budget = MAX_SERIAL_READ_BYTES * (MAX_HEARTBEATS + MAX_PINGS + 4)
    try:
        raw_budget = max(4096, budget * 8)
        read_limit = raw_budget
    except OverflowError:
        read_limit = 1 << 20
    if not callable(log):
        raise ValueError("log must be callable")
    if not callable(getattr(link, "read_some", None)) or not callable(getattr(link, "write", None)):
        raise ValueError("link must provide read_some() and write()")
    clock = time.monotonic if monotonic is None else monotonic
    pause = time.sleep if sleeper is None else sleeper
    if not callable(clock) or not callable(pause):
        raise ValueError("monotonic and sleeper must be callable when supplied")

    # Only the actual production SerialLink type can emit live evidence. Custom/fake adapters
    # cannot opt themselves into measured status by setting a boolean flag.
    simulated = type(link) is not SerialLink
    evidence_status = "simulated" if simulated else "measured_now"
    report = {
        "ok": False,
        "status": "FAIL",
        "evidence_mode": "SIMULATED" if simulated else "LIVE_SERIAL",
        "link": {},
        "device": {},
        "checks": {},
        "unavailable": dict(UNAVAILABLE),
        "notes": list(NOTES),
        "warnings": [],
    }
    decoder = FrameStreamDecoder()
    heartbeat_samples = []
    valid_heartbeat_count = 0
    malformed_heartbeat_count = 0
    io_errors = []

    def record_heartbeat(payload):
        nonlocal valid_heartbeat_count, malformed_heartbeat_count
        try:
            heartbeat = parse_heartbeat(payload)
        except PayloadError:
            malformed_heartbeat_count += 1
            return
        valid_heartbeat_count += 1
        if len(heartbeat_samples) == 100:
            del heartbeat_samples[0]
        heartbeat_samples.append(heartbeat)

    def pump(predicate, timeout_seconds):
        # Finish each returned chunk, then drain already-buffered bytes until one empty read.
        # This preserves frames delivered in bursts without unbounded frame retention.
        deadline = clock() + timeout_seconds
        match = None
        while clock() < deadline:
            try:
                chunk = link.read_some()
            except Exception as failure:
                io_errors.append(f"serial read failed ({failure.__class__.__name__})")
                return match
            for byte in chunk:
                frame = decoder.feed(byte)
                if frame is None:
                    continue
                if frame.type == T_HEARTBEAT:
                    record_heartbeat(frame.payload)
                if match is None and predicate(frame):
                    match = frame
            if match is not None and not chunk:
                return match
            if not chunk:
                pause(min(0.01, max(0.0, deadline - clock())))
        return match

    def timestamp_ms():
        return int(clock() * 1000) & 0xFFFFFFFF

    cap_frame = None
    for attempt in range(3):
        started = clock()
        try:
            link.write(encode_frame(T_HELLO, 1, b"HMNE-G02", timestamp_ms()))
        except Exception as failure:
            io_errors.append(f"serial HELLO write failed ({failure.__class__.__name__})")
            break
        cap_frame = pump(lambda frame: frame.type == T_CAPABILITIES and frame.sequence == 1,
                         HELLO_REPLY_TIMEOUT_SECONDS)
        if cap_frame is not None:
            report["link"]["hello_to_capabilities_ms"] = round((clock() - started) * 1000, 2)
            break
        if io_errors:
            break
        log(f"  no CAPABILITIES after HELLO (attempt {attempt + 1}/3)")

    capabilities_supported = False
    if cap_frame is None:
        report["link"]["capabilities_status"] = "NO_RESPONSE"
        report["warnings"].append(
            "No CAPABILITIES reply. Check the port, exclusive port use, baud (firmware default 115200), running sketch, "
            "and invalid-frame count; wrong-baud data may fail frame validation.")
    else:
        try:
            capabilities = parse_capabilities(cap_frame.payload)
        except PayloadError as failure:
            report["link"]["capabilities_status"] = "UNSUPPORTED" if isinstance(failure, UnsupportedPayload) else "MALFORMED"
            report["warnings"].append(f"CAPABILITIES rejected: {failure}")
        else:
            capabilities_supported = True
            report["link"]["capabilities_status"] = "SUPPORTED"
            for key, value in capabilities.items():
                report["device"][key] = {
                    "value": value,
                    "status": evidence_status,
                    "source": "CAPABILITIES",
                }

    ping_rtts = []
    pongs_echoed = 0
    ping_mismatches = 0
    ping_errors = 0
    ping_timeouts = 0
    pings_not_run = 0
    if capabilities_supported:
        for index in range(pings):
            sequence, payload = 2 + index, os.urandom(6)
            started = clock()
            try:
                link.write(encode_frame(T_PING, sequence, payload, timestamp_ms()))
            except Exception as failure:
                io_errors.append(f"serial PING write failed ({failure.__class__.__name__})")
                pings_not_run = pings - index
                break
            reply = pump(
                lambda frame, seq=sequence: frame.type in (T_PONG, T_ERROR) and frame.sequence == seq,
                PING_REPLY_TIMEOUT_SECONDS,
            )
            if reply is None:
                ping_timeouts += 1
                report["warnings"].append(f"PING {sequence}: no PONG or ERROR reply within 2 s")
            elif reply.type == T_ERROR:
                ping_errors += 1
            else:
                ping_rtts.append((clock() - started) * 1000)
                if reply.payload == payload:
                    pongs_echoed += 1
                else:
                    ping_mismatches += 1
        if ping_rtts:
            report["link"]["ping_rtt_ms"] = {
                "n": len(ping_rtts),
                "min": round(min(ping_rtts), 2),
                "median": round(statistics.median(ping_rtts), 2),
                "max": round(max(ping_rtts), 2),
                "status": "simulated" if simulated else "measured_now (host side)",
            }
    else:
        pings_not_run = pings

    if valid_heartbeat_count < heartbeats:
        pump(lambda _frame: valid_heartbeat_count >= heartbeats, float(timeout_s))

    report["link"].update({
        "heartbeats_received": valid_heartbeat_count,  # retained for existing consumers; now means valid frames
        "valid_heartbeats_received": valid_heartbeat_count,
        "heartbeat_samples_retained": len(heartbeat_samples),
        "heartbeat_samples_limit": 100,
        "malformed_heartbeats_seen": malformed_heartbeat_count,
        "invalid_frames_seen": decoder.invalid,
        "stream_overflows_seen": decoder.overflow,
        "pings_requested": pings,
        "pongs_echoed": pongs_echoed,
        "ping_payload_mismatches": ping_mismatches,
        "ping_error_replies": ping_errors,
        "ping_timeouts": ping_timeouts,
        "pings_not_run": pings_not_run,
    })

    if capabilities_supported:
        for key in ("free_heap_bytes", "min_free_heap_bytes", "uptime_ms"):
            values = [sample[key] for sample in heartbeat_samples if key in sample]
            if values:
                report["device"][key] = {
                    "samples": values,
                    "latest": values[-1],
                    "status": evidence_status,
                    "source": "HEARTBEAT",
                }

    if valid_heartbeat_count < heartbeats:
        report["warnings"].append(
            f"only {valid_heartbeat_count} of {heartbeats} requested valid heartbeats arrived within {timeout_s} s")
    if malformed_heartbeat_count:
        report["warnings"].append(f"ignored {malformed_heartbeat_count} malformed HEARTBEAT payload(s)")
    if io_errors:
        report["warnings"].extend(io_errors)

    heartbeats_ok = valid_heartbeat_count >= heartbeats
    pings_ok = (pongs_echoed == pings and ping_mismatches == 0 and ping_errors == 0 and
                ping_timeouts == 0 and pings_not_run == 0)
    report["checks"] = {
        "capabilities_supported": capabilities_supported,
        "heartbeats_requested": heartbeats,
        "valid_heartbeats_received": valid_heartbeat_count,
        "heartbeats_satisfied": heartbeats_ok,
        "pings_requested": pings,
        "pongs_echoed": pongs_echoed,
        "ping_checks_satisfied": pings_ok,
        "communication_errors": len(io_errors),
    }
    success = capabilities_supported and heartbeats_ok and pings_ok and not io_errors
    report["ok"] = success
    report["status"] = "PASS" if success else "FAIL"
    report["link"]["status"] = report["status"]
    return report


def print_summary(r, log=print):
    l, d = r["link"], r["device"]
    log("\n=== HMNE G02 probe summary ===")
    log(f"overall: {r['status']} Â· evidence: {r['evidence_mode']}")
    if "hello_to_capabilities_ms" in l:
        log(f"HELLO -> supported CAPABILITIES: {l['hello_to_capabilities_ms']} ms")
    if "ping_rtt_ms" in l:
        p = l["ping_rtt_ms"]
        log(f"PING round trip ({p['status']}): min {p['min']} / median {p['median']} / max {p['max']} ms over {p['n']}")
    log(f"valid heartbeats {l.get('valid_heartbeats_received', 0)} "
        f"(retained {l.get('heartbeat_samples_retained', 0)}/{l.get('heartbeat_samples_limit', 100)}), "
        f"malformed {l.get('malformed_heartbeats_seen', 0)}, invalid frames {l.get('invalid_frames_seen', 0)}, "
        f"overflows {l.get('stream_overflows_seen', 0)}")
    for k in ("protocol_version", "firmware_version", "cpu_freq_mhz", "flash_size_bytes", "chip_revision_byte",
              "max_payload_bytes", "wifi_ap_started", "wifi_ap_ip", "wifi_ap_stations"):
        if k in d:
            log(f"  {k:20s} {d[k]['value']} [{d[k]['status']}]")
    for k in ("free_heap_bytes", "min_free_heap_bytes", "uptime_ms"):
        if k in d:
            log(f"  {k:20s} latest {d[k]['latest']}  samples {d[k]['samples']} [{d[k]['status']}]")
    log("Not reported by this firmware: " + ", ".join(UNAVAILABLE))
    for w in r["warnings"]:
        log("WARNING: " + w)


# ----------------------------------------------------------------------------------------------- selftest
def selftest():
    fails = 0

    def check(cond, msg):
        nonlocal fails
        print(("  PASS  " if cond else "  FAIL  ") + msg)
        fails += 0 if cond else 1

    check(crc16_ccitt_false(b"123456789") == 0x29B1, "CRC-16/CCITT-FALSE check value 0x29B1")
    for raw, enc in [(b"\x00", "0101"), (b"\x00\x00", "010101"), (b"\x11\x22\x00\x33", "0311220233"),
                     (b"\x11\x22\x33\x44", "0511223344"), (b"\x11\x00\x00\x00", "0211010101")]:
        check(cobs_encode(raw).hex() == enc and cobs_decode(bytes.fromhex(enc), 141) == raw,
              f"COBS known answer {raw.hex()} <-> {enc}")
    import random
    rng = random.Random(7)
    ok = True
    for i in range(2000):
        plen = rng.choice([0, 1, 2, 127, 128, rng.randrange(0, 129)])
        payload = bytes(rng.choice([0, 0xFF, rng.randrange(256)]) for _ in range(plen))
        f = Frame(rng.randrange(1, 10), rng.randrange(65536), payload, rng.randrange(2 ** 32), rng.randrange(256))
        enc = encode_frame(f.type, f.sequence, f.payload, f.timestamp_ms, f.flags)
        g = decode_frame(enc[:-1])
        ok &= g is not None and g.key() == f.key() and enc.endswith(b"\x00") and b"\x00" not in enc[:-1]
        ok &= len(enc) <= MAX_ENCODED
    check(ok, "2000 random frames round-trip; delimiter appears only at the end; length <= 143")
    for bad in [lambda: encode_frame(0, 1), lambda: encode_frame(10, 1), lambda: encode_frame(4, 1, bytes(129)),
                lambda: encode_frame(4, 1, version=2)]:
        try:
            bad()
            check(False, "invalid frame must not encode")
        except ValueError:
            pass
    check(True, "frames with type 0 / 10, payload 129, version 2 are refused")
    enc = encode_frame(T_PING, 9, b"abc", 123)[:-1]
    flips = [i for i in range(len(enc) * 8) if (lambda e: decode_frame(bytes(e)) is not None)(
        bytearray(enc[:i // 8]) + bytes([enc[i // 8] ^ (1 << (i % 8))]) + enc[i // 8 + 1:])]
    check(not flips, f"no single-bit corruption of a PING frame is accepted ({len(enc) * 8} flips tried)")
    st = SequenceTracker()
    check(st.accept(10) and not st.accept(10) and st.accept(11) and not st.accept(5) and not st.accept(11 + 0x8000)
          and st.accept(11 + 0x7FFF),
          "sequence tracker: first accepted, duplicate/stale refused, step 0x8000 refused, step 0x7FFF accepted")
    dev = FakeDevice()
    rep = run_probe(dev, heartbeats=3, timeout_s=2.0, log=lambda *_: None)
    d = rep["device"]
    check(rep.get("ok") and rep.get("status") == "PASS" and rep["evidence_mode"] == "SIMULATED" and
          rep["link"].get("heartbeats_received") == 5 and rep["link"].get("ping_payload_mismatches") == 0,
          "probe against fake device: five PING echoes, valid heartbeats, simulated evidence and pass checks")
    check(d["cpu_freq_mhz"]["value"] == 240 and d["flash_size_bytes"]["value"] == 4194304 and
          d["max_payload_bytes"]["value"] == 128 and d["free_heap_bytes"]["latest"] == 209500,
          "fake-device CAPABILITIES and HEARTBEAT fields parsed to the expected values")
    check(all(value["status"] == "simulated" for value in d.values()),
          "fake-device CAPABILITIES and HEARTBEAT evidence is tagged simulated, never measured_now")
    check(rep["link"].get("invalid_frames_seen") == 0 and not rep["warnings"], "no invalid frames, no warnings")
    burst = run_probe(FakeDevice(heartbeats=6, burst=True), heartbeats=3, timeout_s=2.0, log=lambda *_: None)
    check(burst["link"].get("heartbeats_received") == 6 and burst["link"].get("ping_payload_mismatches") == 0,
          "regression: CAPABILITIES + 6 heartbeats in ONE read are all kept (no bytes discarded after a match)")
    print("\nSELFTEST PASSED (codec + probe logic only; the fake device is NOT hardware)" if not fails
          else f"\nSELFTEST FAILED ({fails})")
    return 0 if not fails else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="HMNE G02 read-only probe for the Horizon ESP32 coprocessor (protocol v1)")
    ap.add_argument("--port")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--heartbeats", type=int, default=3)
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--pings", type=int, default=5)
    ap.add_argument("--json")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.port:
        ap.error("--port is required (or use --selftest)")
    try:
        validate_probe_parameters(a.heartbeats, a.timeout, a.pings)
    except ValueError as failure:
        ap.error(str(failure))
    if a.baud <= 0:
        ap.error("--baud must be positive")

    # Validate every potentially long-running setting before constructing/opening the UART.
    link = SerialLink(a.port, a.baud)
    close_error = None
    try:
        report = run_probe(link, a.heartbeats, a.timeout, pings=a.pings)
    finally:
        try:
            link.close()
        except Exception as failure:
            close_error = failure
    if close_error is not None:
        report["warnings"].append(f"serial close failed ({close_error.__class__.__name__})")
        report["checks"]["communication_errors"] += 1
        report["ok"] = False
        report["status"] = report["link"]["status"] = "FAIL"
    report["tool"] = {"name": "esp32_probe.py", "version": 2, "taken_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                      "host": platform.platform(), "python": platform.python_version(), "port": a.port, "baud": a.baud}
    print_summary(report)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"\nwritten: {a.json}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
