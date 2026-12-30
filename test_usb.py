import unittest
from unittest.mock import Mock, patch

from td5_usb import probe_usb


class UsbProbeTests(unittest.TestCase):
    @patch("td5_usb.sleep")
    def test_handshake_consumes_echo_and_stops_session(self, _sleep):
        port = Mock()
        port.read_data_bytes.side_effect = [
            b"\x81", bytes.fromhex("13 F7 81 0C"), b"\x03", bytes.fromhex("C1 57 8F AA"),
            b"\x01", bytes.fromhex("82 83"), b"\x01", bytes.fromhex("C2 C3"),
        ]
        probe_usb(port, Mock(), Mock(), lambda _: None)
        self.assertEqual(
            b"".join(call.args[0] for call in port.write_data.call_args_list),
            bytes.fromhex("00 01 81 13 F7 81 0C 01 82 83"),
        )
        port.set_baudrate.assert_called_once_with(10400)

    @patch("td5_usb.sleep")
    def test_rejects_bad_checksum(self, _sleep):
        port = Mock()
        port.read_data_bytes.side_effect = [b"\x03", bytes.fromhex("C1 57 8F AB")]
        with self.assertRaisesRegex(ValueError, "checksum"):
            probe_usb(port, Mock(), Mock(), lambda _: None)

    @patch("td5_usb.sleep")
    def test_temperature_ends_diagnostic_mode_before_closing_kline(self, _sleep):
        from td5_usb import read_temperature_frame

        frame = bytes.fromhex("12 61 1A 0B 27 0C CA 0B 28 0C C0 10 88 00 04 0B 28 0C C0 2F")
        replies = [
            bytes.fromhex("03 C1 57 8F AA"), bytes.fromhex("01 50 51"),
            bytes.fromhex("04 67 01 00 00 6C"), frame,
            bytes.fromhex("01 60 61"), bytes.fromhex("01 C2 C3"),
        ]
        with patch("td5_usb.exchange", side_effect=replies) as exchange:
            self.assertEqual(read_temperature_frame(Mock(), Mock(), Mock(), lambda _: None), frame)
        calls = [call.args[1] for call in exchange.call_args_list]
        self.assertEqual(calls[-2:], [bytes.fromhex("01 20 21"), bytes.fromhex("01 82 83")])

    @patch("td5_usb.sleep")
    def test_rejected_start_closes_previous_session_and_retries_once(self, _sleep):
        replies = [bytes.fromhex(hex_frame) for hex_frame in (
            "03 7F 81 10 13", "01 60 61", "01 C2 C3",
            "03 C1 57 8F AA", "01 C2 C3",
        )]
        with patch("td5_usb.exchange", side_effect=replies) as exchange:
            self.assertEqual(probe_usb(Mock(), Mock(), Mock(), lambda _: None), b"\x57\x8F")
        calls = [call.args[1] for call in exchange.call_args_list]
        self.assertEqual(calls[0], calls[3])
        self.assertEqual(len(calls), 5)


def fault_frame(*offsets):
    data = bytearray(35)
    for offset in offsets:
        data[offset] = 0x40
    frame = bytes((0x25, 0x61, 0x3B)) + bytes(data)
    return frame + bytes((sum(frame) & 0xFF,))


class ClearEngineFaultTests(unittest.TestCase):
    OPEN = [bytes.fromhex("03 C1 57 8F AA"), bytes.fromhex("01 50 51"), bytes.fromhex("04 67 01 00 00 6C")]
    CLOSE = [bytes.fromhex("01 60 61"), bytes.fromhex("01 C2 C3")]
    CLEAR = bytes.fromhex("14 31 DD" + " 00" * 18 + " 22")

    @patch("td5_usb.sleep")
    def test_reads_clears_and_reads_again(self, _sleep):
        from td5_usb import clear_engine_faults

        replies = [*self.OPEN, fault_frame(0, 27), bytes.fromhex("02 71 DD 50"), fault_frame(), *self.CLOSE]
        with patch("td5_usb.exchange", side_effect=replies) as exchange:
            before, after = clear_engine_faults(Mock(), Mock(), Mock(), lambda _: None)
        calls = [call.args[1] for call in exchange.call_args_list]
        self.assertEqual(calls[3:6], [bytes.fromhex("02 21 3B 5E"), self.CLEAR, bytes.fromhex("02 21 3B 5E")])
        self.assertEqual(sum(self.CLEAR[:-1]) & 0xFF, self.CLEAR[-1])
        self.assertEqual((before, after), (fault_frame(0, 27), fault_frame()))

    @patch("td5_usb.sleep")
    def test_refusal_is_reported_and_session_is_closed(self, _sleep):
        from td5_usb import clear_engine_faults

        replies = [*self.OPEN, fault_frame(0), bytes.fromhex("03 7F 31 12 C5"), *self.CLOSE]
        with patch("td5_usb.exchange", side_effect=replies) as exchange:
            with self.assertRaisesRegex(ValueError, "7F 31 12"):
                clear_engine_faults(Mock(), Mock(), Mock(), lambda _: None)
        self.assertEqual(exchange.call_args_list[-1].args[1], bytes.fromhex("01 82 83"))

    @patch("td5_usb.sleep")
    def test_bad_reading_stops_before_erasing(self, _sleep):
        from td5_usb import clear_engine_faults

        replies = [*self.OPEN, bytes.fromhex("03 7F 21 12 B5"), *self.CLOSE]
        with patch("td5_usb.exchange", side_effect=replies) as exchange:
            with self.assertRaises(ValueError):
                clear_engine_faults(Mock(), Mock(), Mock(), lambda _: None)
        self.assertNotIn(self.CLEAR, [call.args[1] for call in exchange.call_args_list])
