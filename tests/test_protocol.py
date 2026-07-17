import pytest
from custom_components.alpicool_ble.protocol import (
    ProtocolError, FrameAccumulator, build_frame, parse_frame,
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
