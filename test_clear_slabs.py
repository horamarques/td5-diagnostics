"""Clearing the SLABS fault memory, against the simulated module."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

import td5_clear_slabs_faults as clear
from td5_slabs import ALLOWED, CURRENT_FAULTS, LOGGED_FAULTS, STOP, read_request
from td5_slabs_sim import SimulatedCar

LOGGED = {(14, 0), (14, 1), (15, 4), (15, 7)}


class ClearTests(unittest.TestCase):
    def setUp(self):
        self.car = SimulatedCar(logged=LOGGED)

    def clear(self):
        return clear.clear_slabs_faults(self.car, "bitbang", "uart", lambda line: None, sleep=self.car.sleep,
                                        clock=self.car.clock, idle=self.car.sleep)

    def bits(self, block):
        return {(fault["byte"], fault["bit"]) for fault in block["faults"]}

    def test_faults_are_read_before_and_after(self):
        result = self.clear()
        self.assertEqual(result["outcome"], "cleared")
        self.assertEqual(self.bits(result["before"]["logged"]), LOGGED)
        self.assertEqual(self.bits(result["after"]["logged"]), set())
        self.assertEqual(self.car.sent.count(clear.CLEAR_FAULTS), 1)
        self.assertEqual(self.car.sent[-1], STOP)

    def test_a_fault_that_is_still_present_comes_back(self):
        self.car.current = {(3, 4)}
        self.car.logged |= {(3, 4)}
        result = self.clear()
        self.assertEqual(result["outcome"], "cleared")
        self.assertEqual(self.bits(result["after"]["current"]), {(3, 4)})

    def test_nothing_is_sent_when_the_first_reading_fails(self):
        for lid in (LOGGED_FAULTS, CURRENT_FAULTS):
            self.car = SimulatedCar(logged=LOGGED)
            self.car.silent.add(read_request(lid))
            self.assertEqual(self.clear()["outcome"], "no_reading")
            self.assertNotIn(clear.CLEAR_FAULTS, self.car.sent)

    def test_nothing_is_sent_when_there_is_nothing_to_clear(self):
        self.car.logged = set()
        self.assertEqual(self.clear()["outcome"], "nothing")
        self.assertNotIn(clear.CLEAR_FAULTS, self.car.sent)

    def test_nothing_is_sent_while_the_car_moves(self):
        self.car.wheel_speeds = (300, 300, 300, 300)
        self.assertEqual(self.clear()["outcome"], "vehicle_moving")
        self.assertNotIn(clear.CLEAR_FAULTS, self.car.sent)

    def test_a_missing_confirmation_is_reported_and_the_faults_are_read_again(self):
        self.car.silent.add(clear.CLEAR_FAULTS)
        result = self.clear()
        self.assertEqual(result["outcome"], "not_confirmed")
        self.assertEqual(self.bits(result["after"]["logged"]), LOGGED)

    def test_the_command_is_not_among_the_frames_a_reading_may_send(self):
        self.assertEqual(clear.CLEAR_FAULTS, bytes.fromhex("03 14 FF FF 15"))
        self.assertNotIn(clear.CLEAR_FAULTS, ALLOWED)
        import dashboard
        for name in ("dashboard.py", "td5_slabs.py"):
            self.assertNotIn("td5_clear_slabs_faults", Path(dashboard.__file__).with_name(name).read_text("utf-8"))


class CommandTests(unittest.TestCase):
    def run_main(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = clear.main(list(args))
        return code, output.getvalue()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder.name)

    def test_it_refuses_without_confirmation(self):
        clear.run_usb_operation, original = None, clear.run_usb_operation
        self.addCleanup(setattr, clear, "run_usb_operation", original)
        with self.assertRaises(SystemExit):
            self.run_main()

    def test_the_simulation_saves_nothing_and_needs_no_cable(self):
        code, text = self.run_main("--simulate")
        self.assertEqual(code, 0)
        self.assertIn("Simulação", text)
        self.assertEqual(os.listdir(), [])

    def test_a_real_run_keeps_a_record_of_both_readings(self):
        car = SimulatedCar(logged=LOGGED)
        original = clear.run_usb_operation
        self.addCleanup(setattr, clear, "run_usb_operation", original)
        clear.run_usb_operation = lambda url, operation: operation(
            car, "bitbang", "uart", lambda line: None, sleep=car.sleep, clock=car.clock, idle=car.sleep)
        code, text = self.run_main("--yes")
        self.assertEqual(code, 0)
        name, = os.listdir()
        self.assertRegex(name, r"td5-falhas-slabs-limpeza-.*\.json")
        record = json.loads(Path(name).read_text("utf-8"))
        self.assertEqual(len(record["before"]["logged"]["faults"]), 4)
        self.assertEqual(record["after"]["logged"]["faults"], [])
        self.assertIn("byte 14, bit 0", text)


if __name__ == "__main__":
    unittest.main()
