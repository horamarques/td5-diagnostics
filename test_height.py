import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from threading import Event

import td5_height
from td5_height import Calibration, LiveHeights, move_to_height, watch_heights
from td5_slabs import (ALLOWED, DOORS, HEIGHTS, LOWER_LEFT, LOWER_RIGHT, RAISE_LEFT, RAISE_RIGHT,
                       START, STOP, WHEEL_SPEEDS, exchange, read_request)
from td5_slabs_sim import SimulatedCar

MOVES = {RAISE_LEFT, RAISE_RIGHT, LOWER_LEFT, LOWER_RIGHT}


def move(car, report=lambda line: None, **options):
    return move_to_height(car, "bitbang", "uart", report, sleep=car.sleep, clock=car.clock,
                          idle=car.sleep, **options)


def moves(car):
    return [request for request in car.sent if request in MOVES]


class CalibrationTests(unittest.TestCase):
    def test_two_measurements_give_the_scale_of_each_side(self):
        calibration = Calibration()
        calibration.add({"left": 120, "right": 125}, {"left": 450, "right": 450}, "t1")
        calibration.add({"left": 150, "right": 155}, {"left": 480, "right": 495}, "t2")
        self.assertAlmostEqual(calibration.to_mm("left", 140), 470)
        self.assertAlmostEqual(calibration.to_mm("right", 135), 465)
        self.assertEqual(calibration.to_count("left", 470), 140)
        self.assertFalse(calibration.estimated("left"))

    def test_one_measurement_uses_the_published_scale_and_says_so(self):
        calibration = Calibration()
        calibration.add({"left": 140, "right": 150}, {"left": 470}, "t1")
        self.assertAlmostEqual(calibration.to_mm("left", 150), 484)
        self.assertTrue(calibration.estimated("left"))
        self.assertIsNone(calibration.to_mm("right", 150))
        with self.assertRaises(ValueError):
            calibration.to_count("right", 470)

    def test_refuses_the_stuck_reading_of_28_november(self):
        calibration = Calibration()
        with self.assertRaises(ValueError):
            calibration.add({"left": 26, "right": 26}, {"left": 470, "right": 470}, "t1")
        self.assertEqual(calibration.points, {"left": [], "right": []})

    def test_refuses_measurements_that_the_counts_do_not_follow_and_keeps_the_old_points(self):
        for count, mm in ((141, 520), (170, 471), (170, 400)):
            calibration = Calibration()
            calibration.add({"left": 140, "right": 140}, {"left": 470, "right": 470}, "t1")
            with self.assertRaises(ValueError):
                calibration.add({"left": 142, "right": count}, {"left": 472, "right": mm}, "t2")
            self.assertEqual([len(points) for points in calibration.points.values()], [1, 1])

    def test_refuses_an_impossible_measurement(self):
        for mm in (0, -5, 1501, float("nan"), float("inf"), "470", True):
            with self.assertRaises(ValueError):
                Calibration().add({"left": 140, "right": 140}, {"left": mm}, "t1")
        with self.assertRaises(ValueError):
            Calibration().add({"left": 140, "right": 140}, {}, "t1")

    def test_file_round_trip_and_damaged_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cal.json"
            self.assertEqual(Calibration.load(path).points, {"left": [], "right": []})
            calibration = Calibration()
            calibration.add({"left": 140, "right": 150}, {"left": 470, "right": 475}, "t1")
            calibration.save(path)
            self.assertEqual(Calibration.load(path).points, calibration.points)
            for damaged in ("[]", '{"left": [{"count": "x"}], "right": []}', "{"):
                path.write_text(damaged, encoding="utf-8")
                with self.assertRaises(ValueError):
                    Calibration.load(path)


class MoveTests(unittest.TestCase):
    def test_raises_both_sides_to_the_target_and_closes_the_session(self):
        car = SimulatedCar(120, 125)
        result = move(car, targets={"left": 145, "right": 150})
        self.assertEqual(result["outcome"], "reached")
        self.assertAlmostEqual(car.height["left"], 145, delta=3)
        self.assertAlmostEqual(car.height["right"], 150, delta=3)
        self.assertEqual(set(moves(car)), {RAISE_LEFT, RAISE_RIGHT})
        self.assertEqual(car.sent[-1], STOP)

    def test_lowers_one_pulse_at_a_time_with_a_reading_after_each(self):
        car = SimulatedCar(150, 150)
        result = move(car, targets={"left": 140})
        self.assertEqual(result["outcome"], "reached")
        self.assertEqual(set(moves(car)), {LOWER_LEFT})
        for index, request in enumerate(car.sent):
            if request == LOWER_LEFT:
                self.assertEqual(car.sent[index + 1], read_request(HEIGHTS))

    def test_already_at_the_target_sends_no_command(self):
        car = SimulatedCar(145, 145)
        self.assertEqual(move(car, targets={"left": 145, "right": 146})["outcome"], "reached")
        self.assertEqual(moves(car), [])

    def test_refuses_the_reading_of_28_november_before_moving_anything(self):
        car = SimulatedCar(stuck=(26, 26))
        self.assertEqual(move(car, targets={"left": 140, "right": 140})["outcome"], "implausible")
        self.assertEqual(moves(car), [])

    def test_stops_when_the_readings_do_not_follow_the_movement(self):
        for target, limit in ((160, td5_height.RAISE_STALL), (120, td5_height.LOWER_STALL)):
            car = SimulatedCar(stuck=(140, 140))
            result = move(car, targets={"left": target})
            self.assertEqual(result["outcome"], "no_movement")
            self.assertLessEqual(len(moves(car)), limit)
            self.assertEqual(car.sent[-1], STOP)

    def test_stops_when_the_car_moves_the_wrong_way(self):
        car = SimulatedCar(140, 140)
        car.gain = -1.0
        result = move(car, targets={"left": 160})
        self.assertEqual(result["outcome"], "wrong_way")
        self.assertLess(len(moves(car)), 8)

    def test_slow_rise_seen_with_the_leaking_bag_is_still_movement(self):
        car = SimulatedCar(140, 140)
        car.gain = 0.25  # About 0.3 counts per pulse.
        result = move(car, targets={"left": 146}, time_limit=600)
        self.assertEqual(result["outcome"], "reached")

    def test_a_leak_after_arrival_is_not_reported_as_success(self):
        car = SimulatedCar(140, 140, leak=0.05)
        original = car.answer

        def answer(request):
            if request in MOVES:
                car.leak = 0.05
            elif car.height["left"] >= 148.5:
                car.leak = 3.0
            return original(request)

        car.answer = answer
        self.assertEqual(move(car, targets={"left": 150})["outcome"], "not_held")

    def test_open_door_or_moving_wheel_refuses_before_moving(self):
        for name, value, outcome in (("door_open", True, "door_open"),
                                     ("wheel_speeds", (124, 124, 140, 124), "vehicle_moving")):
            car = SimulatedCar()
            setattr(car, name, value)
            self.assertEqual(move(car, targets={"left": 150})["outcome"], outcome)
            self.assertEqual(moves(car), [])

    def test_door_opened_during_the_movement_stops_it(self):
        car = SimulatedCar(120, 120)

        def report(line):
            if len(moves(car)) >= 5:
                car.door_open = True

        result = move(car, report, targets={"left": 150})
        self.assertEqual(result["outcome"], "door_open")
        self.assertLessEqual(len(moves(car)), 5 + td5_height.RAISE_BURST)

    def test_missing_safety_or_height_reading_refuses(self):
        for lid in (DOORS, WHEEL_SPEEDS, HEIGHTS):
            car = SimulatedCar()
            car.silent.add(read_request(lid))
            self.assertEqual(move(car, targets={"left": 150})["outcome"], "no_reading")
            self.assertEqual(moves(car), [])

    def test_unconfirmed_command_is_not_repeated(self):
        car = SimulatedCar(130, 130)
        car.silent.add(RAISE_LEFT)
        self.assertEqual(move(car, targets={"left": 150})["outcome"], "refused")
        self.assertEqual(moves(car), [RAISE_LEFT])

    def test_time_limit_and_stop_request(self):
        car = SimulatedCar(115, 115)
        self.assertEqual(move(car, targets={"left": 160}, time_limit=20)["outcome"], "time_limit")
        car, stop = SimulatedCar(115, 115), Event()

        def report(line):
            if len(moves(car)) == 2:
                stop.set()

        self.assertEqual(move(car, report, targets={"left": 160}, stop=stop)["outcome"], "stopped")
        self.assertEqual(len(moves(car)), 2)

    def test_ctrl_c_and_cable_failure_keep_the_record_and_close_the_session(self):
        for error, outcome in ((KeyboardInterrupt(), "stopped"), (OSError("cabo"), "error")):
            car = SimulatedCar(115, 115)
            original = car.answer

            def answer(request):
                if request == RAISE_LEFT and len(moves(car)) == 3:
                    raise error
                return original(request)

            car.answer = answer
            result = move(car, targets={"left": 160})
            self.assertEqual(result["outcome"], outcome)
            self.assertEqual(result["pulses"], {"left": 3, "right": 0})
            self.assertEqual(car.sent[-1], STOP)

    def test_target_outside_the_limits_never_reaches_the_cable(self):
        for targets in ({}, {"left": 109}, {"right": 166}, {"left": 140, "front": 140},
                        {"left": 140.5}, {"left": True}):
            car = SimulatedCar()
            with self.assertRaises(ValueError):
                move(car, targets=targets)
            self.assertEqual(car.sent, [])

    def test_lower_frames_match_the_published_commands_and_stay_out_of_the_read_list(self):
        for request, payload in ((LOWER_LEFT, "31 35 28"), (LOWER_RIGHT, "31 36 28")):
            self.assertEqual(request[1:-1], bytes.fromhex(payload))
            self.assertEqual(sum(request[:-1]) & 0xFF, request[-1])
        self.assertFalse(MOVES & ALLOWED)
        with self.assertRaises(ValueError):
            exchange(SimulatedCar(), LOWER_LEFT, lambda line: None, sleep=lambda s: None)


class LiveTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "cal.json"

    def watch(self, car, live, readings):
        def publish(heights):
            live.publish(heights)
            if len(live.state()["history"]) >= readings or live.state()["missed"] > 9:
                live.stop.set()

        live.start()
        watch_heights(car, "bitbang", "uart", lambda line: None, stop=live.stop, publish=publish,
                      sleep=car.sleep, clock=car.clock, idle=car.sleep)

    def test_reads_only_heights_about_once_a_second_until_stopped(self):
        car, live = SimulatedCar(140, 150), LiveHeights(self.path)
        self.watch(car, live, 4)
        self.assertEqual(set(car.sent), {START, read_request(HEIGHTS), STOP})
        self.assertEqual(live.state()["sample"]["left"], 140)
        self.assertEqual(live.state()["history"], [[140, 150]] * 4)

    def test_one_lost_reply_does_not_end_the_reading_but_silence_does(self):
        car, live = SimulatedCar(140, 150), LiveHeights(self.path)
        original, count = car.answer, []

        def answer(request):
            count.append(request)
            return b"" if len(count) == 3 else original(request)

        car.answer = answer
        self.watch(car, live, 3)
        self.assertEqual(live.state()["missed"], 0)
        car = SimulatedCar()
        car.silent.add(read_request(HEIGHTS))
        with self.assertRaises(RuntimeError):
            self.watch(car, LiveHeights(self.path), 3)
        self.assertEqual(car.sent[-1], STOP)

    def test_millimetres_appear_after_a_calibration_and_survive_a_restart(self):
        live = LiveHeights(self.path)
        live.publish({"left": 140, "right": 150})
        self.assertIsNone(live.state()["sample"]["left_mm"])
        live.add_measurement({"left": 470.0, "right": 480.0})
        self.assertEqual(live.state()["sample"]["left_mm"], 470)
        again = LiveHeights(self.path)
        again.publish({"left": 150, "right": 150})
        self.assertEqual(again.state()["sample"]["left_mm"], 484)
        self.assertEqual(again.state()["calibration"]["left"], {"points": 1, "estimated": True})
        again.clear_calibration()
        self.assertEqual(LiveHeights(self.path).state()["calibration"]["left"]["points"], 0)

    def test_an_implausible_reading_is_flagged_and_never_shown_in_millimetres(self):
        live = LiveHeights(self.path)
        live.publish({"left": 140, "right": 150})
        live.add_measurement({"left": 470.0, "right": 480.0})
        live.publish({"left": 26, "right": 150})
        sample = live.state()["sample"]
        self.assertEqual((sample["left"], sample["left_mm"], sample["right_mm"]), (26, None, 480))
        self.assertEqual(sample["implausible"], ["left"])

    def test_calibration_needs_a_recent_reading(self):
        live = LiveHeights(self.path)
        with self.assertRaises(ValueError):
            live.add_measurement({"left": 470.0})
        live.publish({"left": 140, "right": 150})
        live.clock = lambda: live.sample_clock + 31
        with self.assertRaises(ValueError):
            live.add_measurement({"left": 470.0})


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.addCleanup(setattr, td5_height, "run_usb_operation", td5_height.run_usb_operation)
        self.opened = []
        td5_height.run_usb_operation = self.operation
        self.car = SimulatedCar(140, 150)

    def operation(self, url, operation, report=None):
        self.opened.append(url)
        return operation(self.car, "bitbang", "uart", lambda line: None)

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = td5_height.main([*args, "--calibration", str(self.folder / "cal.json"),
                                        "--out", str(self.folder / "out.json")]) or 0
            except SystemExit as error:
                code = error.code
        return code, out.getvalue()

    def test_set_without_yes_never_opens_the_cable(self):
        code, text = self.run_cli("set", "--left-count", "150")
        self.assertNotEqual(code, 0)
        self.assertIn("--yes", text)
        self.assertEqual(self.opened, [])

    def test_simulation_never_opens_the_cable_and_is_labelled(self):
        for car, code in (("normal", 0), ("stuck", 1), ("leak", 1)):
            result, text = self.run_cli("set", "--mm", "480", "--simulate", car)
            self.assertEqual(result, code, text)
            self.assertIn("SIMULAÇÃO", text)
        self.assertEqual(self.opened, [])
        self.assertTrue(json.loads((self.folder / "out.json").read_text())["simulated"])

    def test_millimetres_without_calibration_are_refused_before_opening_the_cable(self):
        code, text = self.run_cli("set", "--mm", "480", "--yes")
        self.assertNotEqual(code, 0)
        self.assertIn("calibra", text)
        self.assertEqual(self.opened, [])


if __name__ == "__main__":
    unittest.main()
