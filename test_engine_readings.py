import unittest
from unittest.mock import Mock, patch

from td5_usb import decode_engine_identity, decode_engine_pid, read_engine_identity


def frame(payload: bytes) -> bytes:
    raw = bytes((len(payload),)) + payload
    return raw + bytes((sum(raw) & 0xFF,))


VIN_BLOCK = (b"SALLTGM23YA" + bytes.fromhex("00 00 01 00 04 10 20 00 00") + b"NNW"
             + bytes.fromhex("01 23 45"))
VIN_FRAME = frame(bytes((0x5A, 0x87)) + VIN_BLOCK)
PART_FRAME = frame(bytes((0x5A, 0x9A)) + b"NNN" + bytes.fromhex("00 01 30"))


class PedalTests(unittest.TestCase):
    def test_pedal_reply_gives_the_published_throttle_percentage(self):
        reply = frame(bytes.fromhex("61 1B 01 F4 12 5C 00 00 11 EE 13 88"))
        values = decode_engine_pid(reply, 0x1B, "pedal", 10, 1000)
        self.assertEqual(values["throttle"], 45.9)
        self.assertEqual((values["pedal_1"], values["pedal_2"], values["pedal_supply"]),
                         (0.5, 4.7, 5.0))


class IdentityTests(unittest.TestCase):
    def test_part_number_build_date_and_software_number(self):
        identity = decode_engine_identity(VIN_FRAME, b"", PART_FRAME)
        self.assertEqual(identity, {"vin": "SALLTGM23YA000001", "build_date": "2000-10-04",
                                    "software_number": "NNW012345", "part_number": "NNN000130"})

    def test_missing_part_frame_and_impossible_date_are_left_out(self):
        block = bytearray(VIN_BLOCK)
        block[15:19] = bytes.fromhex("31 02 20 00")
        identity = decode_engine_identity(frame(bytes((0x5A, 0x87)) + bytes(block)), b"")
        self.assertEqual(sorted(identity), ["software_number", "vin"])

    def test_part_number_needs_letters_and_decimal_digits(self):
        for data in (b"NN1" + bytes.fromhex("00 01 30"), b"NNN" + bytes.fromhex("00 0A 30")):
            identity = decode_engine_identity(VIN_FRAME, b"", frame(bytes((0x5A, 0x9A)) + data))
            self.assertNotIn("part_number", identity)

    @patch("td5_usb.sleep")
    def test_identity_session_also_asks_for_the_part_number(self, _sleep):
        replies = [bytes.fromhex("03 C1 57 8F AA"), bytes.fromhex("01 50 51"),
                   bytes.fromhex("04 67 01 00 00 6C"), VIN_FRAME, b"", PART_FRAME,
                   bytes.fromhex("01 60 61"), bytes.fromhex("01 C2 C3")]
        with patch("td5_usb.exchange", side_effect=replies) as exchange:
            identity = read_engine_identity(Mock(), Mock(), Mock(), lambda _: None)
        self.assertEqual(identity["part_number"], "NNN000130")
        self.assertIn(bytes.fromhex("02 1A 9A B6"), [call.args[1] for call in exchange.call_args_list])


if __name__ == "__main__":
    unittest.main()
