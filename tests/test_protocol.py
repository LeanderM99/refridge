import pytest
from custom_components.alpicool_ble.protocol import (
    ProtocolError, FrameAccumulator, build_frame, parse_frame,
    FridgeStatus, parse_status,
    bind_command, query_command, set_config_command, set_temp_command,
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


def test_query_and_bind_commands():
    assert query_command() == bytes.fromhex("fefe03010200")
    assert bind_command() == bytes.fromhex("fefe030001ff")


def test_set_temp_commands():
    assert set_temp_command(0, -20) == build_frame(0x05, b"\xec")
    assert set_temp_command(1, 4) == build_frame(0x06, b"\x04")
    with pytest.raises(ValueError):
        set_temp_command(2, 0)


def test_set_config_roundtrip_dual():
    _, payload = parse_frame(DUAL_FRAME)
    status = parse_status(payload)
    assert status.model == 3
    assert status.hot_target == 0
    frame = set_config_command(status, eco_mode=False)
    cmd, out = parse_frame(frame)
    assert cmd == 0x02
    # Layout reverse-engineered from the real app's encodeSetOthers():
    # base 14 bytes (config, run_mode flipped) + zone2 limits (8) +
    # hot_target + model + 0x00 pad = 25 bytes total (NOT a raw echo).
    assert len(out) == 25
    assert out[2] == 0  # Max mode
    assert out[0:2] == payload[0:2]      # locked, powered unchanged
    assert out[3:14] == payload[3:14]    # saver..zone1 corrections unchanged
    assert out[14:22] == payload[18:26]  # zone2 target/max/min/hyst/corrections
    assert out[22] == payload[29]        # hot_target
    assert out[23] == payload[28]        # model
    assert out[24] == 0x00               # trailing pad byte


def test_set_config_matches_live_confirmed_frame():
    # Ground truth: this exact 0x02 frame was sent to the real HyFridge 65
    # Dual zone on 2026-07-23 and DID flip eco True->False (read back
    # correctly). Baseline status payload captured immediately before the
    # write; keep this test byte-exact so the wire format can never
    # silently regress away from what the hardware accepted.
    baseline = bytes.fromhex(
        "000101000608000200000000fe000164"  # bytes 0..15
        "1b03ecf4ec0000000000ec000300"      # bytes 16..29
    )
    assert len(baseline) == 30
    status = parse_status(baseline)
    assert status.eco_mode is True
    frame = set_config_command(status, eco_mode=False)
    assert frame == bytes.fromhex(
        "fefe1c02000100000608000200000000fe00ecf4ec000000000000030005f8"
    )


def test_set_config_single_zone_length():
    _, payload = parse_frame(SINGLE_FRAME)
    status = parse_status(payload)
    cmd, out = parse_frame(set_config_command(status, locked=True))
    assert cmd == 0x02
    assert out[0] == 1
    assert len(out) == 14
