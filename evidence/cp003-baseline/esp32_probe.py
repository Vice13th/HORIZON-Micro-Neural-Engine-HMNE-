#!/usr/bin/env python3
"""
HMNE G02 probe: read-only link and resource probe for the Horizon ESP32 coprocessor (protocol v1).

What it does, and nothing else: opens the serial port, sends HELLO, then a few PINGs, then only LISTENS for
HEARTBEAT frames. It never sends COMMAND, never writes flash and never resets the chip itself. (Opening a port can
still reset boards whose DTR/RTS lines are wired to EN/IO0; that is harmless but visible as a reboot.)

Everything the firmware does not report is listed under "unavailable" with the reason; nothing is guessed.

Usage
  python esp32_probe.py --port COM5 [--baud 115200] [--heartbeats 3] [--timeout 20] [--json probe.json]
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
import os
import platform
import statistics
import struct
import sys
import time

PROTOCOL_VERSION = 1
HEADER_BYTES, CRC_BYTES, MAX_PAYLOAD = 11, 2, 128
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
def parse_capabilities(p):
    """CAPABILITIES payload as built by sendCapabilities() in the sketch (17 bytes for firmware 1.0)."""
    out = {}
    if len(p) >= 1:
        out["protocol_version"] = p[0]
    if len(p) >= 3:
        out["firmware_version"] = f"{p[1]}.{p[2]}"
    if len(p) >= 4:
        out["chip_revision_byte"] = p[3]
    if len(p) >= 6:
        out["cpu_freq_mhz"] = struct.unpack_from("<H", p, 4)[0]
    if len(p) >= 10:
        out["flash_size_bytes"] = struct.unpack_from("<I", p, 6)[0]
    if len(p) >= 11:
        out["wifi_ap_started"] = bool(p[10])
    if len(p) >= 15 and len(p) >= 11 and p[10]:
        out["wifi_ap_ip"] = ".".join(str(x) for x in p[11:15])
    if len(p) >= 16:
        out["max_payload_bytes"] = p[15]
    if len(p) >= 17:
        out["wifi_ap_stations"] = p[16]
    return out


def parse_heartbeat(p):
    """HEARTBEAT payload: u32 uptime ms, u8 AP stations, then (13-byte form) u32 free heap, u32 min free heap."""
    out = {}
    if len(p) >= 5:
        out["uptime_ms"], out["ap_stations"] = struct.unpack_from("<I", p, 0)[0], p[4]
    if len(p) >= 13:
        out["free_heap_bytes"], out["min_free_heap_bytes"] = struct.unpack_from("<II", p, 5)
    return out


# ----------------------------------------------------------------------------------------------- transports
class SerialLink:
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
        waiting = self.ser.in_waiting
        return first + (self.ser.read(waiting) if waiting else b"")

    def close(self):
        self.ser.close()


class FakeDevice:
    """In-memory stand-in for the sketch's DOCUMENTED behaviour (HELLO->CAPABILITIES, PING->PONG, HEARTBEAT).
    It is my re-implementation from reading the sketch, NOT hardware and NOT the firmware. --selftest only."""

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
    "chip_model": "not reported by firmware 1.0 (esptool chip_id, or ESP.getChipModel() in a future CAPABILITIES)",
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


def run_probe(link, heartbeats=3, timeout_s=20.0, pings=5, log=print):
    dec = FrameStreamDecoder()
    seen, hb = [], []

    def pump(pred, seconds):
        # Every byte already read is processed (frames after the match are kept); only then is the match returned.
        deadline = time.monotonic() + seconds
        match = None
        while time.monotonic() < deadline:
            for b in link.read_some():
                f = dec.feed(b)
                if f is None:
                    continue
                seen.append(f)
                if f.type == T_HEARTBEAT:
                    hb.append(parse_heartbeat(f.payload))
                if match is None and pred(f):
                    match = f
            if match is not None:
                return match
        return None

    def ts():
        return int(time.monotonic() * 1000) & 0xFFFFFFFF

    report = {"link": {}, "device": {}, "unavailable": UNAVAILABLE, "notes": NOTES, "warnings": []}
    cap = None
    for attempt in range(3):
        t0 = time.monotonic()
        link.write(encode_frame(T_HELLO, 1, b"HMNE-G02", ts()))
        cap = pump(lambda f: f.type == T_CAPABILITIES and f.sequence == 1, 2.0)
        if cap:
            report["link"]["hello_to_capabilities_ms"] = round((time.monotonic() - t0) * 1000, 2)
            break
        log(f"  no CAPABILITIES after HELLO (attempt {attempt + 1}/3)")
    if cap is None:
        report["link"]["status"] = "FAILED: no CAPABILITIES reply"
        report["warnings"].append(
            "No reply. Check: port number and that no other program holds it, baud (firmware default 115200), that the "
            "Horizon coprocessor sketch is the running firmware, and the invalid-frame counter below (garbage at the "
            "wrong baud shows up as invalid frames).")
    else:
        caps = parse_capabilities(cap.payload)
        if len(cap.payload) != 17:
            report["warnings"].append(f"CAPABILITIES payload is {len(cap.payload)} B; firmware 1.0 sends 17. Fields beyond "
                                      "the payload are unavailable; a newer firmware may have changed the layout.")
        for k, v in caps.items():
            report["device"][k] = {"value": v, "status": "measured_now", "source": "CAPABILITIES"}
        rtts, mismatches, errors = [], 0, 0
        for i in range(pings):
            seq, payload = 2 + i, os.urandom(6)
            t0 = time.monotonic()
            link.write(encode_frame(T_PING, seq, payload, ts()))
            reply = pump(lambda f, s=seq: f.type in (T_PONG, T_ERROR) and f.sequence == s, 2.0)
            if reply is None:
                report["warnings"].append(f"PING {seq}: no reply within 2 s")
            elif reply.type == T_ERROR:
                errors += 1
            else:
                rtts.append((time.monotonic() - t0) * 1000)
                mismatches += reply.payload != payload
        if rtts:
            report["link"]["ping_rtt_ms"] = {"n": len(rtts), "min": round(min(rtts), 2),
                                             "median": round(statistics.median(rtts), 2), "max": round(max(rtts), 2),
                                             "status": "measured_now (host side)"}
        report["link"]["ping_payload_mismatches"] = mismatches
        report["link"]["ping_error_replies"] = errors
    pump(lambda f: len(hb) >= heartbeats, timeout_s)
    report["link"]["heartbeats_received"] = len(hb)
    report["link"]["invalid_frames_seen"] = dec.invalid
    report["link"]["stream_overflows_seen"] = dec.overflow
    if hb:
        for key in ("free_heap_bytes", "min_free_heap_bytes", "uptime_ms"):
            vals = [h[key] for h in hb if key in h]
            if vals:
                report["device"][key] = {"samples": vals, "latest": vals[-1], "status": "measured_now",
                                         "source": "HEARTBEAT"}
        if len(hb) < heartbeats:
            report["warnings"].append(f"only {len(hb)} of {heartbeats} requested heartbeats arrived within {timeout_s} s")
    else:
        report["warnings"].append("no HEARTBEAT frames received")
    return report


def print_summary(r, log=print):
    l, d = r["link"], r["device"]
    log("\n=== HMNE G02 probe summary (values are what the firmware reported; nothing is inferred) ===")
    if "hello_to_capabilities_ms" in l:
        log(f"HELLO -> CAPABILITIES: {l['hello_to_capabilities_ms']} ms")
    if "ping_rtt_ms" in l:
        p = l["ping_rtt_ms"]
        log(f"PING round trip (host-measured): min {p['min']} / median {p['median']} / max {p['max']} ms over {p['n']}")
    log(f"heartbeats {l.get('heartbeats_received', 0)}, invalid frames {l.get('invalid_frames_seen', 0)}, "
        f"overflows {l.get('stream_overflows_seen', 0)}")
    for k in ("protocol_version", "firmware_version", "cpu_freq_mhz", "flash_size_bytes", "chip_revision_byte",
              "max_payload_bytes", "wifi_ap_started", "wifi_ap_ip", "wifi_ap_stations"):
        if k in d:
            log(f"  {k:20s} {d[k]['value']}")
    for k in ("free_heap_bytes", "min_free_heap_bytes", "uptime_ms"):
        if k in d:
            log(f"  {k:20s} latest {d[k]['latest']}  samples {d[k]['samples']}")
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
    check(rep["link"].get("heartbeats_received") == 3 and rep["link"].get("ping_payload_mismatches") == 0,
          "probe against the in-memory fake device: HELLO, 5 PINGs echoed, 3 heartbeats")
    check(d["cpu_freq_mhz"]["value"] == 240 and d["flash_size_bytes"]["value"] == 4194304 and
          d["max_payload_bytes"]["value"] == 128 and d["free_heap_bytes"]["latest"] == 209700,
          "fake-device CAPABILITIES and HEARTBEAT fields parsed to the expected values")
    check(rep["link"].get("invalid_frames_seen") == 0 and not rep["warnings"], "no invalid frames, no warnings")
    burst = run_probe(FakeDevice(heartbeats=6, burst=True), heartbeats=3, timeout_s=2.0, log=lambda *_: None)
    check(burst["link"].get("heartbeats_received") == 6 and burst["link"].get("ping_payload_mismatches") == 0,
          "regression: CAPABILITIES + 6 heartbeats in ONE read are all kept (no bytes discarded after a match)")
    print("\nSELFTEST PASSED (codec + probe logic only; the fake device is NOT hardware)" if not fails
          else f"\nSELFTEST FAILED ({fails})")
    return 0 if not fails else 1


def main():
    ap = argparse.ArgumentParser(description="HMNE G02 read-only probe for the Horizon ESP32 coprocessor (protocol v1)")
    ap.add_argument("--port")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--heartbeats", type=int, default=3)
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--json")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.port:
        ap.error("--port is required (or use --selftest)")
    link = SerialLink(a.port, a.baud)
    try:
        report = run_probe(link, a.heartbeats, a.timeout)
    finally:
        link.close()
    report["tool"] = {"name": "esp32_probe.py", "version": 1, "taken_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                      "host": platform.platform(), "python": platform.python_version(), "port": a.port, "baud": a.baud}
    print_summary(report)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        print(f"\nwritten: {a.json}")
    return 0 if "hello_to_capabilities_ms" in report["link"] else 1


if __name__ == "__main__":
    sys.exit(main())
