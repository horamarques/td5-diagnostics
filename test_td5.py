import unittest

from td5 import decode_coolant

CAPTURE = bytes.fromhex(
    "12 61 1A 0B 61 0B AF 0B 3F 0C 50 0B 2C 0C C0 0B 39 0C 72 1E"
)


class CoolantTests(unittest.TestCase):
    def test_captured_temperature(self):
        self.assertEqual(decode_coolant(CAPTURE), 18.1)

    def test_rejects_malformed_frames(self):
        for frame in (b"", CAPTURE[:-1], CAPTURE[:-1] + b"\x00"):
            with self.subTest(frame=frame), self.assertRaises(ValueError):
                decode_coolant(frame)

    def test_rejects_other_response(self):
        frame = CAPTURE[:2] + b"\x1B" + CAPTURE[3:-1] + b"\x1F"
        with self.assertRaises(ValueError):
            decode_coolant(frame)
