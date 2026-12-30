import unittest
from time import perf_counter

from td5_slabs import (ALLOWED, COMPRESSOR_TEST, RAISE_LEFT, RAISE_RIGHT, SOFTWARE, START,
                       STOP, VIN, decode_abs_inputs, decode_doors, decode_faults,
                       decode_heights, decode_supply, decode_voltages, exchange, fast_init,
                       read_request, read_slabs, split_frames, summary)


def frame(payload: str) -> bytes:
    raw = bytes.fromhex(payload)
    raw = bytes((len(raw),)) + raw
    return raw + bytes((sum(raw) & 0xFF,))


FAULTS = "00 00 00 10 00 00 00 00 00 00 10 00 00 00 00 00"
REPLIES = {
    START: frame("C1 57 8F"),
    bytes.fromhex("02 1A 8A A6"): frame("5A 8A 00 37 44 60"),
    read_request(0x11): frame("61 11 " + FAULTS),
    read_request(0x47): frame("61 47 " + "00 " * 16),
    read_request(0x53): frame("61 53 D2 D2 0F 0F"),
    read_request(0x54): frame("61 54 91 9C 0F 0F"),
    read_request(0x55): frame("61 55 00 00 00 02"),
    read_request(0x56): frame("61 56 00 0F 0F 0F"),
    read_request(0x44): frame("61 44 00 80 01 02 01 01 02 01 02 02 03 04 B3 B1"),
    read_request(0x49): frame("61 49 00 00 01"),
    read_request(0x57): frame("61 57 06 0F 0F 0F"),
    read_request(0x45): frame("61 45 7F"),
    read_request(0x46): frame("61 46 78 76"),
    read_request(0x59): frame("61 59 00 0F 0F 0F"),
    read_request(0x42): frame("61 42 8A 30"),
    read_request(0x43): frame("61 43 7C 00 7D 00 7C 00 7C 01"),
    read_request(0x48): frame("61 48 96 12"),
    read_request(0x50): frame("61 50 72 73 72 74"),
    SOFTWARE: frame("5A 8B " + b"KRTE49B0 HDTE16A0".hex(" ")),
    VIN: frame("5A 8D " + b"SALLTGM23YA000001".hex(" ")),
    STOP: frame("C2"),
}


class FakePort:
    """Half-duplex K-line cable: echoes UART bytes and answers complete frames."""

    def __init__(self, replies):
        self.replies, self.sent = replies, []
        self.rx, self.tx, self.uart, self.pulse = bytearray(), bytearray(), True, []

    def set_baudrate(self, baud):
        pass

    def set_line_property(self, *args):
        pass

    def set_bitmode(self, mask, mode):
        self.uart = mode == "uart"
        self.pulse.append(("mode", perf_counter()))

    def purge_buffers(self):
        self.rx.clear()

    def write_data(self, data):
        if not self.uart:
            self.pulse.append((bytes(data), perf_counter()))
            return
        self.tx.extend(data)
        self.rx.extend(data)
        size = (self.tx[0] & 0x3F) + 4 if self.tx[0] & 0x80 else self.tx[0] + 2
        if len(self.tx) == size:
            request = bytes(self.tx)
            self.sent.append(request)
            self.rx.extend(self.replies.get(request, b""))
            self.tx.clear()

    def read_data_bytes(self, size, attempt=1):
        data = bytes(self.rx[:size])
        del self.rx[:size]
        return data


def session(replies, **options):
    port = FakePort(replies)
    result = read_slabs(port, "bitbang", "uart", lambda line: None,
                        sleep=lambda seconds: None, **options)
    return port, result


class SlabsFrameTests(unittest.TestCase):
    def test_requests_carry_the_published_checksums(self):
        self.assertEqual(read_request(0x11), bytes.fromhex("02 21 11 34"))
        self.assertEqual(read_request(0x54), bytes.fromhex("02 21 54 77"))
        self.assertEqual(sum(START[:-1]) & 0xFF, START[-1])

    def test_split_frames_skips_noise_and_corrupt_frames(self):
        burst = b"\xFF" + frame("7F 81 10") + frame("C1 57 8F") + bytes.fromhex("02 61 54 00")
        self.assertEqual(split_frames(burst), [frame("7F 81 10"), frame("C1 57 8F")])

    def test_only_read_only_frames_are_allowed(self):
        services = {request[3] if request[0] & 0x80 else request[1] for request in ALLOWED}
        self.assertEqual(services, {0x81, 0x1A, 0x21, 0x82})
        for payload in ("14 FF FF", "31 30 28", "3B 01 00"):
            with self.assertRaises(ValueError):
                exchange(FakePort({}), frame(payload), lambda line: None, sleep=lambda s: None)


class SlabsWakeUpTests(unittest.TestCase):
    def test_pattern_is_25_ms_low_then_25_ms_high(self):
        port = FakePort({})
        fast_init(port, "bitbang", "uart", lambda seconds: None)
        ready = perf_counter()
        levels = [(value, at) for value, at in port.pulse if value != "mode"]
        self.assertEqual([value for value, _ in levels], [b"\x01", b"\x00", b"\x01"])
        low, high = levels[2][1] - levels[1][1], ready - levels[2][1]
        for duration in (low, high):
            self.assertGreaterEqual(duration, 0.0249)
            self.assertLess(duration, 0.045)
        self.assertTrue(port.uart)


class SlabsDecodeTests(unittest.TestCase):
    def test_published_fault_block(self):
        faults = decode_faults(bytes.fromhex(FAULTS))
        self.assertEqual([(fault["byte"], fault["bit"]) for fault in faults], [(3, 4), (10, 4)])
        self.assertIn("dianteira direita", faults[0]["text"])

    def test_unknown_bits_keep_their_position(self):
        faults = decode_faults(bytes((0x81,)) + bytes(15))
        self.assertEqual([(f["bit"], f["text"]) for f in faults],
                         [(0, "não identificada"), (7, "não identificada")])

    def test_rejects_short_replies(self):
        for decode, data in ((decode_faults, bytes(15)), (decode_supply, b"\xD2"),
                             (decode_heights, b"")):
            with self.assertRaises(ValueError):
                decode(data)

    def test_supply_and_heights(self):
        supply = decode_supply(bytes.fromhex("D2 C0 0F 0F"))
        self.assertEqual((supply["left_v"], supply["right_v"]), (5.04, 4.61))
        self.assertEqual((supply["left_status"], supply["right_status"]),
                         ("dentro da referência", "abaixo da referência"))
        self.assertEqual(decode_heights(bytes.fromhex("91 9C 0F 0F")), {"left": 145, "right": 156})


    def test_door_bit_ignores_the_unknown_bits(self):
        self.assertFalse(decode_doors(bytes.fromhex("FE 0F 0F 0F"))["open"])
        self.assertTrue(decode_doors(bytes.fromhex("01 0F 0F 0F"))["open"])
        with self.assertRaises(ValueError):
            decode_doors(b"")

    def test_summary_reports_only_door_changes(self):
        _, result = session(REPLIES, samples=1)
        result["doors"] = [{"time": time, "raw": raw, "open": raw == "01"}
                           for time, raw in ((1, "00"), (2, "00"), (3, "01"), (4, "01"), (5, "00"))]
        self.assertEqual([line for line in summary(result) if line.startswith("Portas")],
                         ["Portas aos 1 s: portas fechadas · 00", "Portas aos 3 s: porta aberta · 01",
                          "Portas aos 5 s: portas fechadas · 00"])


    def test_published_gear_and_transfer_switch_examples(self):
        names = ("neutral", "reverse", "transfer_low", "diff_lock")
        for raw, active in (("82 28", ()), ("83 29", ("neutral",)), ("8A 30", ("reverse",)),
                            ("86 2C", ("transfer_low",)), ("92 38", ("diff_lock",))):
            switches = decode_abs_inputs(bytes.fromhex(raw), None, None, None)["switches"]
            self.assertEqual(tuple(name for name in names if switches[name]), active)

    def test_abs_inputs_leave_out_missing_and_short_blocks(self):
        self.assertEqual(decode_abs_inputs(None, bytes(7), bytes(1), bytes(3)), {})
        self.assertEqual(
            decode_abs_inputs(None, bytes.fromhex("7C 00 7D 00 7C 00 7C 01"),
                              bytes.fromhex("96 12"), bytes.fromhex("72 73 72 74")),
            {"wheel_speeds_raw": [124, 125, 124, 380], "brake_raw": 0x9612,
             "wheel_sensor_v": [2.28, 2.3, 2.28, 2.32]})


class SlabsSessionTests(unittest.TestCase):
    def test_reads_identification_faults_and_sls_inputs(self):
        port, result = session(REPLIES, samples=2, door_samples=2)
        self.assertEqual(result["keywords"], "57 8F")
        self.assertEqual(result["identification"], "00 37 44 60")
        self.assertEqual(len(result["logged_faults"]["faults"]), 2)
        self.assertEqual(result["current_faults"]["faults"], [])
        self.assertEqual(result["supply"]["left_v"], 5.04)
        self.assertEqual([(s["left"], s["right"]) for s in result["heights"]], [(145, 156)] * 2)
        self.assertEqual(result["compressor_raw"], "00 00 00 02")
        self.assertEqual([door["open"] for door in result["doors"]], [False, False])
        self.assertEqual(port.sent[0], START)
        self.assertEqual(port.sent[-1], STOP)
        self.assertTrue(set(port.sent) <= ALLOWED)

    def test_engine_reject_in_the_same_burst_does_not_hide_the_slabs_reply(self):
        replies = {**REPLIES, START: frame("7F 81 10") + frame("C1 57 8F")}
        _, result = session(replies, samples=1)
        self.assertEqual(result["keywords"], "57 8F")
        self.assertTrue(any("sessão do motor" in line for line in result["frames"]))

    def test_silent_module_fails_without_sending_requests(self):
        port = FakePort({})
        with self.assertRaises(RuntimeError):
            read_slabs(port, "bitbang", "uart", lambda line: None,
                       sleep=lambda seconds: None, attempts=2)
        self.assertEqual(port.sent, [START, START])

    def test_watch_cycles_record_faults_heights_and_doors(self):
        port, result = session(REPLIES, samples=1, watch=2)
        self.assertEqual([(s["current_raw"], s["heights_raw"], s["doors_raw"])
                          for s in result["watch"]],
                         [("00 " * 15 + "00", "91 9C 0F 0F", "00 0F 0F 0F")] * 2)
        self.assertEqual(len([line for line in summary(result) if line.startswith("Vigia")]), 1)
        self.assertTrue(set(port.sent) <= ALLOWED)

    def test_engine_samples_record_voltages_and_raw_candidates(self):
        port, result = session(REPLIES, samples=1, engine_samples=2)
        self.assertEqual([(s["battery_v"], s["supply_v"], s["49"], s["57"])
                          for s in result["engine"]],
                         [(11.19, 11.06, "00 00 01", "06 0F 0F 0F")] * 2)
        self.assertTrue(any("bateria 11.19 V" in line for line in summary(result)))
        self.assertTrue(set(port.sent) <= ALLOWED)
        with self.assertRaises(ValueError):
            decode_voltages(bytes(13))

    def test_settings_blocks_are_read_raw_and_only_on_request(self):
        _, result = session(REPLIES, samples=1)
        self.assertNotIn("settings", result)
        port, result = session(REPLIES, samples=1, settings=True)
        self.assertEqual(result["settings"], {"45": "7F", "46": "78 76", "49": "00 00 01",
                                              "59": "00 0F 0F 0F"})
        self.assertIn("Definições (bruto) 46: 78 76", summary(result))
        self.assertTrue(set(port.sent) <= ALLOWED)

    def test_raise_routines_alternate_sides_and_only_on_request(self):
        low = {**REPLIES, read_request(0x54): frame("61 54 1A 1A 0F 0F"),
               RAISE_LEFT: frame("71 33 20"), RAISE_RIGHT: frame("71 34 20")}
        port, result = session(low, samples=1)
        self.assertFalse({RAISE_LEFT, RAISE_RIGHT} & set(port.sent))
        self.assertNotIn("raise", result)
        port, result = session(low, samples=1, raise_pulses=2)
        routines = [request for request in port.sent if request[1] == 0x31]
        self.assertEqual(routines, [RAISE_LEFT, RAISE_RIGHT] * 2)
        self.assertEqual([(p["side"], p["accepted"], p["heights_raw"]) for p in result["raise"]],
                         [("left", True, "1A 1A 0F 0F"), ("right", True, "1A 1A 0F 0F")] * 2)

    def test_chained_raise_reads_heights_every_few_routines_and_after_the_last(self):
        low = {**REPLIES, read_request(0x54): frame("61 54 1A 1A 0F 0F"),
               RAISE_LEFT: frame("71 33 20"), RAISE_RIGHT: frame("71 34 20")}
        port, result = session(low, samples=1, raise_pulses=3, raise_read_every=4)
        sent = port.sent[port.sent.index(RAISE_LEFT):-1]
        self.assertEqual(sent, [RAISE_LEFT, RAISE_RIGHT, RAISE_LEFT, RAISE_RIGHT,
                                read_request(0x54), RAISE_LEFT, RAISE_RIGHT, read_request(0x54)])
        self.assertEqual(["heights_raw" in pulse for pulse in result["raise"]],
                         [False, False, False, True, False, True])
        self.assertEqual(len([line for line in summary(result) if line.startswith("Subida")]), 2)

    def test_raise_stops_at_the_ceiling_on_refusal_and_without_a_height(self):
        accepted = {RAISE_LEFT: frame("71 33 20"), RAISE_RIGHT: frame("71 34 20")}
        low = {**REPLIES, read_request(0x54): frame("61 54 1A 1A 0F 0F")}
        blind = {**low, **accepted}
        del blind[read_request(0x54)]
        for replies in ({**REPLIES, **accepted}, {**low, RAISE_LEFT: frame("7F 31 22")}, blind):
            port, result = session(replies, samples=1, raise_pulses=5)
            self.assertEqual([request for request in port.sent if request[1] == 0x31],
                             [RAISE_LEFT])
            self.assertEqual(len(result["raise"]), 1)
            self.assertEqual(port.sent[-1], STOP)

    def test_abs_inputs_and_identity_are_read_only_on_request(self):
        extra = {read_request(0x42), read_request(0x43), read_request(0x48),
                 read_request(0x50), SOFTWARE, VIN}
        port, result = session(REPLIES, samples=1)
        self.assertFalse(extra & set(port.sent))
        port, result = session(REPLIES, samples=1, abs_inputs=True, identity=True)
        self.assertTrue(extra <= set(port.sent) <= ALLOWED)
        self.assertTrue(result["abs"]["switches"]["reverse"])
        self.assertEqual(result["abs"]["wheel_speeds_raw"], [124, 125, 124, 380])
        self.assertEqual(result["software"], ["KRTE49B0", "HDTE16A0"])
        self.assertEqual(result["vin"], "SALLTGM23YA000001")
        self.assertTrue(any(line.startswith("Interruptores: marcha-atrás")
                            for line in summary(result)))

    def test_unanswered_software_and_malformed_vin_are_reported_as_missing(self):
        replies = {**REPLIES, VIN: frame("5A 8D " + b"SALLTGM23YA00000I".hex(" "))}
        del replies[SOFTWARE]
        _, result = session(replies, samples=1, identity=True)
        self.assertIsNone(result["software"])
        self.assertIsNone(result["vin"])

    def test_compressor_routine_is_sent_once_and_only_on_request(self):
        replies = {**REPLIES, COMPRESSOR_TEST: frame("71 30 20")}
        port, result = session(replies, samples=1)
        self.assertNotIn(COMPRESSOR_TEST, port.sent)
        self.assertNotIn("compressor_test", result)
        port, result = session(replies, samples=1, compressor_test=True)
        self.assertEqual(port.sent.count(COMPRESSOR_TEST), 1)
        self.assertEqual(result["compressor_test"]["reply"], "20")
        self.assertEqual([(s["compressor_raw"], s["heights_raw"])
                          for s in result["compressor_test"]["samples"]],
                         [("00 00 00 02", "91 9C 0F 0F")] * 8)
        self.assertEqual(port.sent[-1], STOP)

    def test_refused_compressor_routine_is_reported_and_not_monitored(self):
        replies = {**REPLIES, COMPRESSOR_TEST: frame("7F 31 22")}
        port, result = session(replies, samples=1, compressor_test=True)
        self.assertEqual(result["compressor_test"], {"reply": None, "samples": []})
        self.assertTrue(any("recusado (0x22)" in line for line in result["frames"]))
        self.assertEqual(port.sent[-2:], [COMPRESSOR_TEST, STOP])

    def test_missing_and_refused_reads_are_reported_without_ending_the_session(self):
        replies = {**REPLIES, read_request(0x53): frame("7F 21 12")}
        del replies[read_request(0x55)]
        port, result = session(replies, samples=1)
        self.assertIsNone(result["supply"])
        self.assertIsNone(result["compressor_raw"])
        self.assertEqual(result["heights"][0]["left"], 145)
        self.assertTrue(any("recusado (0x12)" in line for line in result["frames"]))
        self.assertEqual(port.sent[-1], STOP)


if __name__ == "__main__":
    unittest.main()
