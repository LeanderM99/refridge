import pytest
from custom_components.alpicool_ble.protocol import (
    ProtocolError, FrameAccumulator, build_frame, parse_frame,
    FridgeStatus, parse_status,
)

QUERY = bytes.fromhex("fefe03010200")


def test_build_query_frame():
    assert build_frame(0x01) == QUERY


def test_build_set_temp_frame():
    # cmd 0x05, payload = int8 -20 (0xEC): fe+fe+04+05+ec = 0x2F1
    assert build_frame(0x05, bytes([0xEC])) == bytes.fromhex("fefe0405ec02f1")


def test_parse_frame_roundtrip():
    cmd, payload = parse_frame(build_frame(0x02, b"\x01\x02\x03"))
    assert cmd == 0x02
    assert payload == b"\x01\x02\x03"


def test_parse_frame_accepts_doubled_checksum():
    good = bytearray(build_frame(0x01))
    csum = int.from_bytes(good[-2:], "big") * 2
    good[-2:] = csum.to_bytes(2, "big")
    cmd, _ = parse_frame(bytes(good))
    assert cmd == 0x01


def test_parse_frame_rejects_bad_checksum():
    bad = bytearray(build_frame(0x01))
    bad[-1] ^= 0xFF
    with pytest.raises(ProtocolError):
        parse_frame(bytes(bad))


def test_parse_frame_rejects_bad_header():
    with pytest.raises(ProtocolError):
        parse_frame(bytes.fromhex("fefd03010200"))


def test_accumulator_reassembles_fragments():
    frame = build_frame(0x02, bytes(range(30)))  # long frame, > 20 bytes
    acc = FrameAccumulator()
    assert acc.feed(frame[:20]) == []
    assert acc.feed(frame[20:]) == [frame]


def test_accumulator_handles_two_frames_and_garbage():
    f1, f2 = build_frame(0x01), build_frame(0x05, b"\x05")
    acc = FrameAccumulator()
    out = acc.feed(b"\x00\x00" + f1 + f2)  # leading garbage skipped
    assert out == [f1, f2]


def test_accumulator_retains_split_header_byte():
    """Regression test: frame is dropped if header 0xFE 0xFE is split across feed() calls.

    When feed(b'\x00\xfe') is called (garbage + first byte of header),
    and next feed() starts with the second 0xfe, both halves should be retained.
    """
    frame = build_frame(0x01)
    acc = FrameAccumulator()
    # Feed garbage (0x00) followed by the first byte of the header (0xfe)
    chunk1 = b"\x00\xfe"
    out1 = acc.feed(chunk1)
    assert out1 == [], "First chunk should not yield complete frame"

    # Feed the rest of the frame (starting with second 0xfe)
    chunk2 = frame[1:]
    out2 = acc.feed(chunk2)
    # Should successfully reconstruct the frame
    assert out2 == [frame], f"Expected {[frame]}, got {out2}"


def test_build_frame_with_large_payload_checksums_correctly():
    """Regression test: checksum masking for large payloads.

    build_frame must mask checksum to 16 bits like parse_frame does,
    defensive against sum overflow.
    """
    # Create a large but valid payload (max 252 bytes for single-byte len field)
    large_payload = bytes([0xFF] * 252)

    # This should not raise OverflowError
    frame = build_frame(0x01, large_payload)

    # Verify the frame can be parsed back
    cmd, payload = parse_frame(frame)
    assert cmd == 0x01
    assert payload == large_payload

    # Verify checksum is masked to 16 bits (same as parse_frame does)
    expected_sum = sum(frame[:-2]) & 0xFFFF
    got_checksum = int.from_bytes(frame[-2:], "big")
    assert got_checksum == expected_sum


# Captured live from Hyckes HyFridge 65 Dual zone, 2026-07-17
DUAL_FRAME = bytes.fromhex(
    "fefe21010001010006080002000000"
    "00fe000264"
    "1a05ecf4ec0000000000ed000300"
    "076f"
)
# From neftaly/esphome-alpicool docs/protocol.md test vector
SINGLE_FRAME = bytes.fromhex("fefe150100010000f114ec02000000000000f3640c03056c")


def test_parse_status_dual_zone():
    cmd, payload = parse_frame(DUAL_FRAME)
    assert cmd == 0x01
    s = parse_status(payload)
    assert s.locked is False
    assert s.powered is True
    assert s.eco_mode is True
    assert s.battery_saver == 0
    assert s.fahrenheit is False
    assert s.battery_percent == 100
    assert s.voltage == pytest.approx(26.5)
    assert len(s.zones) == 2
    z1, z2 = s.zones
    assert (z1.target, z1.current, z1.temp_max, z1.temp_min) == (6, 2, 8, 0)
    assert z1.hysteresis == 2
    assert (z2.target, z2.current, z2.temp_max, z2.temp_min) == (-20, -19, -12, -20)


def test_parse_status_single_zone():
    cmd, payload = parse_frame(SINGLE_FRAME)
    s = parse_status(payload)
    assert len(s.zones) == 1
    z1 = s.zones[0]
    assert (z1.target, z1.current, z1.temp_max, z1.temp_min) == (-15, -13, 20, -20)
    assert s.powered is True
    assert s.eco_mode is False
    assert s.battery_percent == 100
    assert s.voltage == pytest.approx(12.3)


def test_parse_status_too_short():
    with pytest.raises(ProtocolError):
        parse_status(b"\x00" * 10)
