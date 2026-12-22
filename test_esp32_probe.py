#!/usr/bin/env python3
"""Deterministic host tests for esp32_probe.py; no serial device or firmware is used."""
import contextlib
import io
import struct
import sys
import types
import unittest
from unittest import mock

import esp32_probe as probe


def valid_capabilities(**overrides):
    payload = bytearray(17)
    payload[0:4] = bytes((probe.PROTOCOL_VERSION, 1, 0, 3))
    struct.pack_into("<H", payload, 4, 240)
    struct.pack_into("<I", payload, 6, 4 * 1024 * 1024)
    payload[10] = 1
    payload[11:15] = bytes((192, 168, 4, 1))
    payload[15] = probe.MAX_PAYLOAD
    payload[16] = 2
    for key, value in overrides.items():
        if key == "protocol":
            payload[0] = value
        elif key == "firmware_major":
            payload[1] = value
        elif key == "firmware_minor":
            payload[2] = value
        elif key == "ap_enabled":
            payload[10] = value
        elif key == "max_payload":
            payload[15] = value
    return bytes(payload)


def health_heartbeat(uptime=1000, free_heap=200000, min_free_heap=190000):
    return struct.pack("<IBII", uptime, 1, free_heap, min_free_heap)


class VirtualTime:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(seconds, 0.001)


class ScriptedLink:
    """A simulated peer for run_probe's same bounded read/write seam."""
    is_simulated = True

    def __init__(self, capabilities=None, heartbeats=None, ping_mode="echo"):
        self.capabilities = valid_capabilities() if capabilities is None else capabilities
        self.heartbeats = [health_heartbeat()] if heartbeats is None else list(heartbeats)
        self.ping_mode = ping_mode
        self.decoder = probe.FrameStreamDecoder()
        self.output = bytearray()
        self.written_frames = []
        self.read_calls = 0

    def _queue(self, kind, sequence, payload=b""):
        self.output.extend(probe.encode_frame(kind, sequence, payload))

    def write(self, data):
        for byte in data:
            frame = self.decoder.feed(byte)
            if frame is None:
                continue
            self.written_frames.append(frame)
            if frame.type == probe.T_HELLO:
                if self.capabilities is not None:
                    self._queue(probe.T_CAPABILITIES, frame.sequence, self.capabilities)
                for index, heartbeat in enumerate(self.heartbeats, start=1):
                    self._queue(probe.T_HEARTBEAT, index, heartbeat)
            elif frame.type == probe.T_PING:
                if self.ping_mode == "echo":
                    self._queue(probe.T_PONG, frame.sequence, frame.payload)
                elif self.ping_mode == "mismatch":
                    self._queue(probe.T_PONG, frame.sequence, bytes([frame.payload[0] ^ 1]) + frame.payload[1:])
                elif self.ping_mode == "error":
                    self._queue(probe.T_ERROR, frame.sequence, b"\x02")
                elif self.ping_mode == "none":
                    pass
                else:
                    raise AssertionError("unknown scripted ping mode")

    def read_some(self):
        self.read_calls += 1
        size = min(4096, len(self.output))
        chunk = bytes(self.output[:size])
        del self.output[:size]
        return chunk

    def close(self):
        pass


class ProbeParameterTests(unittest.TestCase):
    def test_invalid_parameters_are_rejected_before_link_io(self):
        cases = [
            {"heartbeats": 0}, {"heartbeats": 101}, {"heartbeats": True},
            {"timeout_s": 0}, {"timeout_s": -1}, {"timeout_s": 120.1},
            {"timeout_s": float("nan")}, {"timeout_s": float("inf")}, {"timeout_s": True},
            {"timeout_s": 10 ** 1000},
            {"pings": -1}, {"pings": 21}, {"pings": True},
        ]
        for override in cases:
            with self.subTest(override=override):
                args = {"heartbeats": 3, "timeout_s": 1.0, "pings": 1}
                args.update(override)
                link = ScriptedLink()
                with self.assertRaises(ValueError):
                    probe.run_probe(link, **args, log=lambda *_: None)
                self.assertEqual([], link.written_frames)
                self.assertEqual(0, link.read_calls)

    def test_cli_rejects_invalid_settings_before_opening_serial(self):
        with mock.patch.object(probe, "SerialLink", side_effect=AssertionError("UART opened")):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                probe.main(["--port", "NOT-A-PORT", "--heartbeats", "101"])
        self.assertEqual(2, raised.exception.code)
        self.assertIn("heartbeats must be an integer in 1..100", stderr.getvalue())


class PayloadContractTests(unittest.TestCase):
    def test_firmware_10_capabilities_decodes_exact_supported_layout(self):
        decoded = probe.parse_capabilities(valid_capabilities())
        self.assertEqual(1, decoded["protocol_version"])
        self.assertEqual("1.0", decoded["firmware_version"])
        self.assertEqual(3, decoded["chip_revision_byte"])
        self.assertEqual(240, decoded["cpu_freq_mhz"])
        self.assertEqual(4 * 1024 * 1024, decoded["flash_size_bytes"])
        self.assertTrue(decoded["wifi_ap_started"])
        self.assertEqual("192.168.4.1", decoded["wifi_ap_ip"])
        self.assertEqual(128, decoded["max_payload_bytes"])
        self.assertEqual(2, decoded["wifi_ap_stations"])

    def test_firmware_12_capabilities_decodes_supported_layout(self):
        self.assertEqual("1.2", probe.parse_capabilities(valid_capabilities(firmware_minor=2))["firmware_version"])
        self.assertEqual("1.3", probe.parse_capabilities(valid_capabilities(firmware_minor=3))["firmware_version"])
        with self.assertRaises(ValueError):
            probe.parse_capabilities(valid_capabilities(firmware_minor=4))

    def test_capabilities_rejects_non_exact_lengths_and_non_bytes(self):
        for length in (0, 1, 16, 18, 128):
            with self.subTest(length=length), self.assertRaises(probe.PayloadError):
                probe.parse_capabilities(bytes(length))
        for payload in (None, "not-bytes", [0] * 17):
            with self.subTest(payload=payload), self.assertRaises(probe.PayloadError):
                probe.parse_capabilities(payload)

    def test_capabilities_rejects_unsupported_protocol_firmware_and_payload_limit(self):
        cases = (
            valid_capabilities(protocol=2),
            valid_capabilities(firmware_major=2),
            valid_capabilities(firmware_minor=1),
            valid_capabilities(max_payload=127),
            valid_capabilities(max_payload=129),
        )
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(probe.UnsupportedPayload):
                probe.parse_capabilities(payload)

    def test_capabilities_rejects_undefined_ap_flag(self):
        for flag in (2, 255):
            with self.subTest(flag=flag), self.assertRaises(probe.PayloadError):
                probe.parse_capabilities(valid_capabilities(ap_enabled=flag))

    def test_heartbeat_accepts_exact_legacy_form_without_heap_claims(self):
        decoded = probe.parse_heartbeat(struct.pack("<IB", 0xFFFFFFFF, 4))
        self.assertEqual(0xFFFFFFFF, decoded["uptime_ms"])
        self.assertEqual(4, decoded["ap_stations"])
        self.assertEqual("legacy", decoded["format"])
        self.assertNotIn("free_heap_bytes", decoded)
        self.assertNotIn("min_free_heap_bytes", decoded)

    def test_heartbeat_health_form_decodes_unsigned_values_and_valid_heap_relation(self):
        decoded = probe.parse_heartbeat(health_heartbeat(0xFFFFFFFF, 0xFFFFFFFF, 0x80000000))
        self.assertEqual(0xFFFFFFFF, decoded["uptime_ms"])
        self.assertEqual(0xFFFFFFFF, decoded["free_heap_bytes"])
        self.assertEqual(0x80000000, decoded["min_free_heap_bytes"])
        self.assertEqual("health", decoded["format"])

    def test_heartbeat_rejects_every_unsupported_length_non_bytes_and_bad_heap_relation(self):
        for length in (0, 4, 6, 12, 14, 128):
            with self.subTest(length=length), self.assertRaises(probe.PayloadError):
                probe.parse_heartbeat(bytes(length))
        for payload in (None, "not-bytes", [0] * 13):
            with self.subTest(payload=payload), self.assertRaises(probe.PayloadError):
                probe.parse_heartbeat(payload)
        with self.assertRaises(probe.PayloadError):
            probe.parse_heartbeat(health_heartbeat(free_heap=5, min_free_heap=6))


class ProbeResultTests(unittest.TestCase):
    def test_success_requires_supported_capabilities_valid_heartbeats_and_echoed_pings(self):
        link = ScriptedLink(heartbeats=[health_heartbeat(i) for i in range(1, 4)])
        report = probe.run_probe(link, heartbeats=3, timeout_s=0.1, pings=2, log=lambda *_: None)
        self.assertTrue(report["ok"])
        self.assertEqual("PASS", report["status"])
        self.assertTrue(report["checks"]["capabilities_supported"])
        self.assertEqual(3, report["checks"]["valid_heartbeats_received"])
        self.assertEqual(2, report["checks"]["pongs_echoed"])
        self.assertFalse(any(frame.type == probe.T_COMMAND for frame in link.written_frames))

    def test_documented_upper_probe_bounds_are_accepted(self):
        heartbeats = [health_heartbeat(i) for i in range(1, 101)]
        report = probe.run_probe(ScriptedLink(heartbeats=heartbeats), heartbeats=100,
                                 timeout_s=120.0, pings=20, log=lambda *_: None)
        self.assertTrue(report["ok"])
        self.assertEqual(100, report["link"]["valid_heartbeats_received"])
        self.assertEqual(20, report["link"]["pongs_echoed"])

    def test_unsupported_capabilities_fail_and_suppress_ping_or_device_claims(self):
        link = ScriptedLink(capabilities=valid_capabilities(protocol=2))
        report = probe.run_probe(link, heartbeats=1, timeout_s=0.01, pings=1, log=lambda *_: None)
        self.assertFalse(report["ok"])
        self.assertEqual("UNSUPPORTED", report["link"]["capabilities_status"])
        self.assertEqual(1, report["link"]["pings_not_run"])
        self.assertNotIn("protocol_version", report["device"])
        self.assertFalse(any(frame.type == probe.T_PING for frame in link.written_frames))

    def test_malformed_heartbeats_never_become_heap_evidence(self):
        link = ScriptedLink(heartbeats=[b"bad", health_heartbeat(free_heap=5, min_free_heap=6),
                                        struct.pack("<IB", 12, 0)])
        report = probe.run_probe(link, heartbeats=1, timeout_s=0.01, pings=0, log=lambda *_: None)
        self.assertTrue(report["ok"])
        self.assertEqual(1, report["link"]["valid_heartbeats_received"])
        self.assertEqual(2, report["link"]["malformed_heartbeats_seen"])
        self.assertEqual(0, report["link"]["pings_requested"])
        self.assertNotIn("free_heap_bytes", report["device"])

    def test_heartbeat_retention_is_bounded_but_all_valid_frames_are_counted(self):
        heartbeats = [health_heartbeat(i, free_heap=1000 + i, min_free_heap=900 + i) for i in range(1, 151)]
        report = probe.run_probe(ScriptedLink(heartbeats=heartbeats), heartbeats=100,
                                 timeout_s=0.01, pings=0, log=lambda *_: None)
        self.assertTrue(report["ok"])
        self.assertEqual(150, report["link"]["valid_heartbeats_received"])
        self.assertEqual(100, report["link"]["heartbeat_samples_retained"])
        self.assertEqual(100, len(report["device"]["uptime_ms"]["samples"]))
        self.assertEqual(150, report["device"]["uptime_ms"]["latest"])

    def test_fake_link_evidence_is_never_labeled_measured_now(self):
        report = probe.run_probe(ScriptedLink(), heartbeats=1, timeout_s=0.01, pings=1, log=lambda *_: None)
        self.assertEqual("SIMULATED", report["evidence_mode"])
        self.assertTrue(all(item["status"] == "simulated" for item in report["device"].values()))
        self.assertEqual("simulated", report["link"]["ping_rtt_ms"]["status"])

    def test_missing_valid_heartbeat_fails_overall_status(self):
        report = probe.run_probe(ScriptedLink(heartbeats=[b"bad"]), heartbeats=1,
                                 timeout_s=0.03, pings=0, log=lambda *_: None)
        self.assertFalse(report["ok"])
        self.assertFalse(report["checks"]["heartbeats_satisfied"])

    def test_cli_exit_code_requires_complete_probe_success(self):
        output = io.StringIO()
        with mock.patch.object(probe, "SerialLink", return_value=ScriptedLink(heartbeats=[])):
            with contextlib.redirect_stdout(output):
                self.assertEqual(1, probe.main(["--port", "SIMULATED", "--heartbeats", "1",
                                                "--timeout", "0.01", "--pings", "0"]))
        self.assertIn("overall: FAIL", output.getvalue())

        output = io.StringIO()
        with mock.patch.object(probe, "SerialLink", return_value=ScriptedLink()):
            with contextlib.redirect_stdout(output):
                self.assertEqual(0, probe.main(["--port", "SIMULATED", "--heartbeats", "1",
                                                "--timeout", "0.01", "--pings", "0"]))
        self.assertIn("overall: PASS Â· evidence: SIMULATED", output.getvalue())

    def test_mismatched_error_and_missing_pongs_each_fail(self):
        virtual_time = VirtualTime()
        mismatch = probe.run_probe(ScriptedLink(ping_mode="mismatch"), heartbeats=1, timeout_s=0.01, pings=1,
                                   log=lambda *_: None, monotonic=virtual_time, sleeper=virtual_time.sleep)
        self.assertFalse(mismatch["ok"])
        self.assertEqual(1, mismatch["link"]["ping_payload_mismatches"])

        error = probe.run_probe(ScriptedLink(ping_mode="error"), heartbeats=1, timeout_s=0.01, pings=1,
                                log=lambda *_: None)
        self.assertFalse(error["ok"])
        self.assertEqual(1, error["link"]["ping_error_replies"])

        virtual_time = VirtualTime()
        missing = probe.run_probe(ScriptedLink(ping_mode="none"), heartbeats=1, timeout_s=0.01, pings=1,
                                  log=lambda *_: None, monotonic=virtual_time, sleeper=virtual_time.sleep)
        self.assertFalse(missing["ok"])
        self.assertEqual(1, missing["link"]["ping_timeouts"])


class SerialReadBoundTests(unittest.TestCase):
    def test_serial_read_some_never_reads_more_than_4096_bytes(self):
        instances = []

        class FakeSerial:
            def __init__(self):
                self.in_waiting = 100000
                self.read_sizes = []
                instances.append(self)

            def open(self):
                pass

            def close(self):
                pass

            def read(self, size):
                self.read_sizes.append(size)
                return b"x" * size

        with mock.patch.dict(sys.modules, {"serial": types.SimpleNamespace(Serial=FakeSerial)}):
            link = probe.SerialLink("FAKE", 115200)
            try:
                data = link.read_some()
            finally:
                link.close()
        self.assertEqual(4096, len(data))
        self.assertEqual([1, 4095], instances[0].read_sizes)


if __name__ == "__main__":
    unittest.main()
