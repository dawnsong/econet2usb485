import struct
import unittest

from econet_monitor import (
    ACK_COMMAND,
    DEFAULT_DATAPOINTS,
    HEADER_SIZE,
    address_bytes,
    build_parser,
    build_read_request,
    crc16,
    decode_class2_response,
    decode_response,
    extract_frames,
)


def make_frame(dst: int, src: int, command: int, payload: bytes) -> bytes:
    frame = (
        address_bytes(dst)
        + address_bytes(src)
        + bytes((len(payload), 0, 0, command))
        + payload
    )
    return frame + crc16(frame).to_bytes(2, "little")


class EcoNetMonitorTests(unittest.TestCase):
    def test_parser_defaults_to_datapoint_ids(self) -> None:
        args = build_parser().parse_args(["--port", "COM3"])
        self.assertEqual(args.datapoints, tuple(DEFAULT_DATAPOINTS))

    def test_crc_and_read_request(self) -> None:
        self.assertEqual(crc16(b"123456789"), 0xBB3D)
        frame = build_read_request("UPHTRTMP", 0x1280, 0x340)
        self.assertEqual(len(frame), HEADER_SIZE + 12 + 2)
        self.assertEqual(frame[:5], bytes.fromhex("80 00 12 80 00"))
        self.assertEqual(frame[5:10], bytes.fromhex("80 00 03 40 00"))
        self.assertEqual(frame[13], 0x1E)
        self.assertEqual(frame[HEADER_SIZE], 2)
        self.assertEqual(crc16(frame[:-2]), int.from_bytes(frame[-2:], "little"))

    def test_extract_frames_resynchronizes_and_keeps_partial_tail(self) -> None:
        frame = make_frame(0x340, 0x1280, ACK_COMMAND, b"\x07\x00\x80\x00" + struct.pack(">f", 125.5))
        buffer = bytearray(b"noise" + frame[:10])
        self.assertEqual(extract_frames(buffer), [])
        self.assertEqual(buffer, bytearray(frame[:10]))
        buffer.extend(frame[10:])
        self.assertEqual(extract_frames(buffer), [frame])
        self.assertEqual(buffer, bytearray())

    def test_extract_frames_discards_bad_crc(self) -> None:
        frame = bytearray(make_frame(0x340, 0x1280, ACK_COMMAND, b"\x01"))
        frame[-1] ^= 0xFF
        valid = make_frame(0x340, 0x1280, ACK_COMMAND, b"\x01")
        buffer = bytearray(frame + valid)
        self.assertEqual(extract_frames(buffer), [valid])

    def test_decode_float_text_and_enum(self) -> None:
        self.assertEqual(
            decode_response(b"\x00\x80\x00" + struct.pack(">f", 122.25)),
            "122.25",
        )
        self.assertEqual(decode_response(b"\x01\x80\x00Heat Pump  "), "Heat Pump")
        self.assertEqual(
            decode_response(b"\x02\x80\x00\x02\x04Eco "),
            "2 (Eco)",
        )

    def test_decode_class2_response_unwraps_single_datapoint(self) -> None:
        float_item = b"\x00\x80\x00" + struct.pack(">f", 125.5)
        text_item = b"\x01\x80\x00Heat Pump  "
        self.assertEqual(
            decode_class2_response(bytes((len(float_item),)) + float_item),
            "125.5",
        )
        self.assertEqual(
            decode_class2_response(bytes((len(text_item),)) + text_item),
            "Heat Pump",
        )
        self.assertTrue(decode_class2_response(b"\x07\x00\x80").startswith("invalid Class 2"))


if __name__ == "__main__":
    unittest.main()
