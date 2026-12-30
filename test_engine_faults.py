import unittest

from td5_usb import decode_engine_faults


def fault_frame(bitmap):
    raw = bytes((len(bitmap) + 2, 0x61, 0x3B)) + bitmap
    return raw + bytes((sum(raw) & 0xFF,))


class EngineFaultTests(unittest.TestCase):
    def test_maps_little_endian_bits_without_using_checksum(self):
        bitmap = bytes((0x81, 0x02)) + bytes(32) + bytes((0x80,))
        self.assertEqual(decode_engine_faults(fault_frame(bitmap)), ["01-1", "01-8", "02-2", "35-8"])

    def test_accepts_empty_bitmap(self):
        self.assertEqual(decode_engine_faults(fault_frame(bytes(35))), [])

    def test_rejects_truncated_and_corrupt_frames(self):
        with self.assertRaises(ValueError):
            decode_engine_faults(fault_frame(bytes(34)))
        with self.assertRaises(ValueError):
            decode_engine_faults(fault_frame(bytes(35))[:-1] + b"\x00")

    def test_discovery_capture_preserves_native_positions(self):
        frame = bytes.fromhex(
            "25 61 3B 40 00 00 01 00 00 00 00 00 00 00 00 00 00 02 C4 00 00 20 "
            "00 02 01 00 80 00 28 01 40 00 00 02 00 00 00 00 D6"
        )
        codes = decode_engine_faults(frame)
        self.assertEqual(len(codes), 15)
        self.assertEqual(codes[:2], ["01-7", "04-1"])
        self.assertEqual(codes[-1], "31-2")
