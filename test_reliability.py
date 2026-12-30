"""Lost replies, reconnection, alerts and the corrected engine readings."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

import dashboard
from td5_usb import decode_engine_pid, engine_readings

TEMPERATURE = bytes.fromhex("12 61 1A 0B 27 0C CA 0B 28 0C C0 10 88 00 04 0B 28 0C C0 2F")


def frame(text):
    payload = bytes.fromhex(text)
    raw = bytes((len(payload),)) + payload
    return raw + bytes((sum(raw) & 0xFF,))


class FakeEcu:
    """Answers each request from a table. `lost` lists the request numbers that get no reply."""

    def __init__(self, stop, replies, *, lost=None, cycles=3):
        self.stop, self.replies, self.lost = stop, replies, lost or {}
        self.cycles, self.counts, self.samples = cycles, {}, []

    def exchange(self, _port, request, _report):
        if request[0] == 0x81:
            return bytes.fromhex("03 C1 57 8F AA")
        fixed = {0x10: "01 50 51", 0x27: "04 67 01 00 00 6C", 0x20: "01 60 61", 0x82: "01 C2 C3"}
        if request[1] in fixed:
            return bytes.fromhex(fixed[request[1]])
        pid = request[2]
        self.counts[pid] = count = self.counts.get(pid, 0) + 1
        error = self.lost.get((pid, count)) or self.lost.get(pid)
        if error:
            raise error
        if pid == 0x1A:
            return TEMPERATURE
        if pid in self.replies:
            return self.replies[pid]
        return frame("7F 21 12")

    def publish(self, sample):
        self.samples.append(sample)
        if len(self.samples) >= self.cycles:
            self.stop.set()


def run_engine(ecu, lines=None):
    # Waiting is skipped, but a stop request still ends the loop.
    ecu.stop.wait = lambda _seconds=None: ecu.stop.is_set()
    port = Mock()
    with patch("td5_usb.sleep"), patch("td5_usb.exchange", side_effect=ecu.exchange):
        engine_readings(port, Mock(), Mock(), (lines.append if lines is not None else lambda _: None),
                        stop=ecu.stop, publish=ecu.publish)
    return port


RPM = frame("61 09 02 EE")
NO_REPLY = TimeoutError("Expected 1 K-line bytes, received no bytes")


class LostReplyTests(unittest.TestCase):
    def test_one_lost_temperature_reply_is_asked_again(self):
        ecu = FakeEcu(Event(), {0x09: RPM}, lost={(0x1A, 2): NO_REPLY})
        run_engine(ecu)
        self.assertEqual(len(ecu.samples), 3)

    def test_one_damaged_temperature_reply_is_asked_again(self):
        ecu = FakeEcu(Event(), {0x09: RPM}, lost={(0x1A, 2): ValueError("Unexpected K-line echo: 00")})
        port = run_engine(ecu)
        self.assertEqual(len(ecu.samples), 3)
        port.purge_buffers.assert_called()

    def test_temperature_reply_with_a_bad_checksum_is_asked_again(self):
        ecu = FakeEcu(Event(), {0x09: RPM})
        answer = ecu.exchange

        def corrupt(port, request, report):
            reply = answer(port, request, report)
            if request[2:3] == b"\x1a" and ecu.counts[0x1A] == 2:
                return reply[:-1] + b"\x00"
            return reply

        ecu.exchange = corrupt
        run_engine(ecu)
        self.assertEqual(len(ecu.samples), 3)

    def test_repeated_silence_ends_the_session_so_that_it_can_be_reopened(self):
        ecu = FakeEcu(Event(), {}, lost={(0x1A, 2): NO_REPLY, (0x1A, 3): NO_REPLY})
        with self.assertRaises(TimeoutError):
            run_engine(ecu)
        self.assertEqual(len(ecu.samples), 1)

    def test_damaged_optional_reply_does_not_end_the_session(self):
        ecu = FakeEcu(Event(), {0x09: RPM}, lost={(0x09, 2): ValueError("Unexpected K-line echo: 00")})
        run_engine(ecu)
        self.assertEqual([sample.get("rpm") for sample in ecu.samples], [750, None, 750])

    def test_reading_that_never_answers_is_asked_only_twice_before_a_pause(self):
        ecu = FakeEcu(Event(), {}, lost={0x09: NO_REPLY}, cycles=6)
        run_engine(ecu)
        self.assertEqual(ecu.counts[0x09], 2)

    def test_unrecognised_reply_is_reported_with_its_bytes(self):
        lines = []
        ecu = FakeEcu(Event(), {0x09: frame("61 09 02 EE 00")})
        run_engine(ecu, lines)
        self.assertIn("PID 09: resposta não reconhecida · 05 61 09 02 EE 00 5F", lines)


class DecoderTests(unittest.TestCase):
    def test_short_pedal_reply(self):
        # Frame published for a Td5 whose ECU sends 8 data bytes, with the pedal released.
        values = decode_engine_pid(frame("61 1B 02 86 11 1C 00 00 13 92"), 0x1B, "pedal", (8, 10), 1000)
        self.assertEqual(values, {"pedal_1": 0.646, "pedal_2": 4.38, "throttle": 0.0, "pedal_supply": 5.01})

    def test_monitoring_accepts_the_short_pedal_reply(self):
        ecu = FakeEcu(Event(), {0x1B: frame("61 1B 02 86 11 1C 08 B6 13 92")})
        run_engine(ecu)
        self.assertEqual(ecu.samples[-1]["throttle"], 22.3)

    def switches(self, data):
        return decode_engine_pid(frame("61 1E " + data), 0x1E, "switches", 2, 1)

    def test_cruise_switches_are_inactive_when_their_bits_are_clear(self):
        values = self.switches("00 82")
        self.assertEqual([values[key] for key in ("cruise_main", "cruise_set", "cruise_resume")], [False] * 3)

    def test_cruise_set_and_resume_follow_their_own_bits(self):
        held = self.switches("0C 82")
        self.assertEqual([held[key] for key in ("cruise_main", "cruise_set", "cruise_resume")], [True, True, False])
        held = self.switches("14 82")
        self.assertEqual([held[key] for key in ("cruise_main", "cruise_set", "cruise_resume")], [True, False, True])

    def test_both_brake_switches_agree(self):
        released, pressed = self.switches("00 82"), self.switches("01 02")
        self.assertEqual((released["brake_primary"], released["brake_secondary"]), (False, False))
        self.assertEqual((pressed["brake_primary"], pressed["brake_secondary"]), (True, True))


class BoardCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.board = dashboard.Dashboard(self.folder / "log.csv")
        self.addCleanup(setattr, dashboard, "run_usb_operation", dashboard.run_usb_operation)
        self.addCleanup(setattr, dashboard, "RECONNECT_DELAYS", getattr(dashboard, "RECONNECT_DELAYS", None))
        dashboard.RECONNECT_DELAYS = (0.01,)

    def wait_for(self, condition):
        deadline = time.monotonic() + 3
        while not condition(self.board.state()):
            self.assertLess(time.monotonic(), deadline, self.board.state()["connection"])
            time.sleep(0.005)


class ReconnectionTests(BoardCase):
    def monitor(self, *sessions):
        """Each session is a function(publish, stop). Returns the list of sessions opened."""
        opened = []

        def operation(url, reader, report=None):
            opened.append(url)
            sessions[min(len(opened), len(sessions)) - 1](reader.keywords["publish"], reader.keywords["stop"])

        dashboard.run_usb_operation = operation
        self.board.action("monitor_usb", {})
        return opened

    @staticmethod
    def drop(publish, stop):
        publish({"coolant": 80.0})
        raise TimeoutError("no bytes")

    @staticmethod
    def hold(publish, stop):
        publish({"coolant": 81.0})
        stop.wait(3)

    @staticmethod
    def silent(publish, stop):
        raise TimeoutError("no bytes")

    def test_monitoring_and_recording_continue_after_the_connection_is_lost(self):
        opened = self.monitor(self.drop, self.silent, self.hold)
        self.wait_for(lambda state: state["live_sample"].get("coolant") == 81.0)
        state = self.board.state()
        self.assertEqual(len(opened), 3)
        self.assertTrue(state["monitoring"] and state["recording"])
        self.assertFalse(state["reconnecting"])
        text = self.board.log.read_text(encoding="utf-8")
        self.assertIn("80.0", text)
        self.assertIn("81.0", text)
        self.board.action("stop_monitor", {})
        self.wait_for(lambda state: not state["busy"])
        self.assertEqual(self.board.state()["connection"], "Monitorização USB terminada")

    def test_lost_connection_is_shown_as_an_alert(self):
        self.monitor(self.drop, self.silent)
        self.wait_for(lambda state: state["reconnecting"])
        state = self.board.state()
        self.assertIn("A religar", state["connection"])
        self.assertTrue(any("Ligação ao motor perdida" in alert for alert in state["app_alerts"]))
        self.board.action("stop_monitor", {})
        self.wait_for(lambda state: not state["busy"])
        self.assertFalse(self.board.state()["reconnecting"])

    def test_stop_ends_a_long_wait_between_attempts(self):
        dashboard.RECONNECT_DELAYS = (60,)
        self.monitor(self.drop)
        self.wait_for(lambda state: state["reconnecting"])
        self.board.action("stop_monitor", {})
        self.wait_for(lambda state: not state["busy"])

    def test_first_connection_failure_is_reported_at_once(self):
        opened = self.monitor(self.silent)
        self.wait_for(lambda state: not state["busy"])
        self.assertEqual(len(opened), 1)
        self.assertIn("Monitorização interrompida", self.board.state()["connection"])

    def test_missing_and_unrecognised_replies_stay_in_the_diagnostic_report(self):
        self.board.trace("PID 1B: resposta não reconhecida · 03 7F 21 12 B5")
        self.board.trace("PID 01: sem resposta")
        for _ in range(200):
            self.board.trace("TX 02 21 1A 3D")
        self.assertEqual(self.board.state()["diagnostic"]["pid_problems"],
                         {"1B": "resposta não reconhecida · 03 7F 21 12 B5", "01": "sem resposta"})


class AlertTests(BoardCase):
    def raised(self, row, *, ticks=(10, 14)):
        previous = ticks[0] - 1
        for tick in ticks:
            self.board.update_alerts(row, tick, previous)
            previous = tick
        return [alert.removeprefix("Alerta da app · ") for alert in self.board.app_alerts]

    def test_limits_are_active_by_default(self):
        self.assertEqual(self.raised({"coolant": 106}), ["Temperatura do líquido acima do limite"])
        self.assertEqual(self.raised({"battery": 11.8}), ["Tensão da bateria abaixo do limite"])
        self.assertEqual(self.raised({"boost": 1.35}), ["Pressão do turbo acima do limite"])

    def test_normal_readings_raise_nothing(self):
        self.assertEqual(self.raised({"coolant": 97, "battery": 14.0, "boost": 1.2, "rpm": 742}), [])
        self.assertEqual(self.raised({"battery": 12.4, "rpm": 0}), [])

    def test_low_voltage_with_the_engine_running_means_no_charge(self):
        self.assertEqual(self.raised({"battery": 12.6, "rpm": 750}), ["Alternador sem carregar"])

    def test_one_slow_sample_does_not_silence_an_active_alert(self):
        self.assertTrue(self.raised({"coolant": 110}, ticks=(10, 14, 19)))

    def test_empty_limits_saved_before_get_the_new_defaults(self):
        config = self.folder / "old.json"
        config.write_text(json.dumps({"usb_url": dashboard.DEFAULT_USB_URL, "preferences": {
            "coolant_max": None, "battery_min": None, "boost_max": 1.1}}), encoding="utf-8")
        prefs = dashboard.Dashboard(self.folder / "log.csv", config).preferences
        self.assertEqual((prefs["coolant_max"], prefs["battery_min"], prefs["boost_max"]), (105, 12.0, 1.1))

    def test_limit_disabled_from_now_on_stays_disabled(self):
        prefs = {**self.board.preferences, "coolant_max": None}
        self.board.action("config", {"usb_url": dashboard.DEFAULT_USB_URL, "preferences": prefs})
        self.assertIsNone(dashboard.Dashboard(self.board.log).preferences["coolant_max"])

    def test_sound_choice_is_validated(self):
        self.assertEqual(dashboard.validated_preferences({})["alert_sound"], "yes")
        with self.assertRaises(ValueError):
            dashboard.validated_preferences({"alert_sound": "loud"})


if __name__ == "__main__":
    unittest.main()
