import tempfile
import time
import unittest
from pathlib import Path
from threading import Event

import dashboard
from td5_trips import TripStore

START = 1_800_000_000.0
MOVING = {"speed": 90, "rpm": 2000, "fuel_lph": 9.0, "coolant": 88.0}
IDLE = {"speed": 0, "rpm": 750, "fuel_lph": 1.0, "coolant": 88.0}


class StoreCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "log.viagens.db"
        self.store = TripStore(self.path)

    def drive(self, seconds, values=MOVING, start=START, step=2, store=None):
        """Feed one sample every step seconds. Return the time of the last one."""
        store = store or self.store
        for offset in range(0, seconds + 1, step):
            store.sample(values, start + offset)
        return start + seconds


class TripRecordingTests(StoreCase):
    def test_distance_fuel_and_average_consumption_follow_the_samples(self):
        self.drive(3600)
        trip = self.store.summary()
        self.assertAlmostEqual(trip["trip_km"], 90, places=2)
        self.assertAlmostEqual(trip["trip_liters"], 9, places=2)
        self.assertAlmostEqual(trip["trip_l100"], 10, places=2)
        self.assertAlmostEqual(trip["trip_speed"], 90, places=1)
        self.assertAlmostEqual(trip["trip_minutes"], 60, places=2)

    def test_changing_speed_uses_the_mean_of_both_samples(self):
        self.store.sample({**MOVING, "speed": 0}, START)
        self.store.sample({**MOVING, "speed": 72}, START + 5)
        self.assertAlmostEqual(self.store.current["km"], 0.05)

    def test_idling_adds_time_and_fuel_but_no_distance(self):
        self.drive(600, IDLE)
        trip = self.store.summary()
        self.assertEqual(trip["trip_km"], 0)
        self.assertAlmostEqual(trip["idle_minutes"], 10)
        self.assertAlmostEqual(trip["trip_liters"], 1 / 6, places=3)
        self.assertIsNone(trip["trip_l100"])

    def test_ignition_on_with_the_engine_stopped_is_not_a_trip(self):
        self.drive(600, {"speed": 0, "rpm": 0, "coolant": 20.0})
        self.assertIsNone(self.store.current)
        self.assertFalse(self.path.exists())

    def test_a_missing_speed_reply_is_bridged(self):
        self.store.sample(MOVING, START)
        self.store.sample({"rpm": 2000, "coolant": 88.0}, START + 10)
        self.store.sample(MOVING, START + 20)
        self.assertAlmostEqual(self.store.current["km"], 0.5)
        self.assertAlmostEqual(self.store.current["estimated_km"], 0.5)

    def test_a_long_gap_while_moving_is_reported_and_not_invented(self):
        self.store.sample(MOVING, START)
        self.store.sample(MOVING, START + 300)
        self.assertEqual(self.store.current["km"], 0)
        self.assertEqual(self.store.current["missing_seconds"], 300)

    def test_a_short_stop_is_not_reported_as_missing_data(self):
        self.store.sample(IDLE, START)
        self.store.sample(IDLE, START + 300)
        self.assertEqual(self.store.current["missing_seconds"], 0)

    def test_a_clock_that_goes_back_does_not_change_the_distance(self):
        end = self.drive(60)
        before = self.store.current["km"]
        self.store.sample(MOVING, end - 300)
        self.assertEqual(self.store.current["km"], before)


class TripHistoryTests(StoreCase):
    def test_a_pause_under_ten_minutes_keeps_the_same_trip(self):
        end = self.drive(600)
        self.drive(600, start=end + 500)
        self.assertEqual(len(self.store.trips()), 1)

    def test_a_longer_pause_starts_another_trip(self):
        end = self.drive(600)
        self.drive(600, start=end + 700)
        trips = self.store.trips()
        self.assertEqual(len(trips), 2)
        self.assertGreater(trips[0]["started_at"], trips[1]["started_at"])

    def test_the_trip_continues_after_the_app_restarts(self):
        end = self.drive(600)
        self.store.flush()
        again = TripStore(self.path)
        self.drive(600, start=end + 60, store=again)
        trips = again.trips()
        self.assertEqual(len(trips), 1)
        self.assertAlmostEqual(trips[0]["km"], 31.5, places=1)

    def test_a_crash_loses_only_the_last_seconds(self):
        self.drive(600)
        self.assertGreater(TripStore(self.path).trips()[0]["km"], 14.7)

    def test_ending_a_trip_by_hand_starts_another(self):
        end = self.drive(600)
        self.store.close()
        self.assertEqual(self.store.summary(), {})
        self.drive(600, start=end + 2)
        self.assertEqual(len(self.store.trips()), 2)

    def test_moving_the_car_a_few_metres_is_not_kept(self):
        end = self.drive(60, IDLE)
        self.store.close()
        self.drive(600, start=end + 2)
        self.assertEqual(len(self.store.trips()), 1)

    def test_points_give_speed_and_consumption_over_time(self):
        self.drive(600)
        self.store.flush()
        points = self.store.points(self.store.trips()[0]["id"])
        self.assertGreaterEqual(len(points), 59)
        self.assertEqual(points[0], {"minute": 0, "speed": 90, "fuel_lph": 9.0, "coolant": 88.0})

    def test_deleting_a_trip_removes_its_points_and_keeps_the_total(self):
        self.store.set_odometer(200_000, START)
        self.drive(600)
        self.store.close()
        trip = self.store.trips()[0]["id"]
        total = self.store.odometer()["km"]
        self.store.delete(trip)
        self.assertEqual(self.store.trips(), [])
        self.assertEqual(self.store.points(trip), [])
        self.assertEqual(self.store.odometer()["km"], total)

    def test_deleting_an_unknown_trip_is_refused(self):
        with self.assertRaises(ValueError):
            self.store.delete(99)

    def test_csv_export_has_one_line_per_trip(self):
        self.drive(3600)
        lines = self.store.export().decode().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("inicio_utc,fim_utc,km"))
        self.assertIn(",90.0,", lines[1])
        self.assertTrue(lines[1].endswith(",,"))

    def test_csv_export_keeps_the_estimate_beside_the_corrected_fuel(self):
        self.drive(3600)
        line = self.store.export({"factor": 1.1}).decode().splitlines()[1].split(",")
        self.assertEqual((line[7], line[-2]), ("9.0", "9.9"))


class OdometerTests(StoreCase):
    def test_there_is_no_total_before_the_first_reading(self):
        self.drive(600)
        self.assertIsNone(self.store.odometer())

    def test_driving_adds_to_the_reading(self):
        self.store.set_odometer(200_000, START)
        self.drive(3600)
        self.assertAlmostEqual(self.store.odometer()["km"], 200_090, places=1)

    def test_the_total_survives_a_restart(self):
        self.store.set_odometer(200_000, START)
        self.drive(3600)
        self.store.flush()
        self.assertAlmostEqual(TripStore(self.path).odometer()["km"], 200_090, places=1)

    def test_a_correction_replaces_the_total_and_shows_the_difference(self):
        self.store.set_odometer(200_000, START)
        end = self.drive(3600)
        self.store.set_odometer(200_100, end)
        reading = self.store.odometer()
        self.assertEqual(reading["km"], 200_100)
        self.assertEqual(reading["added"], 0)
        self.assertAlmostEqual(reading["difference"], 10, places=1)

    def test_invalid_readings_are_refused(self):
        for value in (-1, 2_000_000, float("nan"), "200000", None, True):
            with self.assertRaises(ValueError):
                self.store.set_odometer(value, START)


class DashboardTripTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = Path(folder.name) / "log.csv"
        self.board = dashboard.Dashboard(self.log)
        self.addCleanup(setattr, dashboard, "run_usb_operation", dashboard.run_usb_operation)

    def monitor(self, samples, error=None):
        """Run one monitoring session that publishes the given samples."""
        def answer(url, operation, report=None):
            for values in samples:
                operation.keywords["publish"](dict(values))
            if error:
                raise error

        dashboard.run_usb_operation = answer
        self.board.action("monitor_usb", {})
        deadline = time.monotonic() + 2
        while self.board.state()["busy"] and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.board.state()

    def test_monitoring_the_car_publishes_and_saves_the_trip(self):
        state = self.monitor([{"coolant": 88.0, "speed": 90, "rpm": 2000, "injection": 20.0}] * 3)
        self.assertIn("trip_km", state["live_sample"])
        self.assertIn("trip_liters", state["live_sample"])
        self.assertIsNotNone(TripStore(self.board.trips.path).current)

    def test_a_lost_connection_keeps_the_trip_open(self):
        self.addCleanup(setattr, dashboard, "RECONNECT_DELAYS", dashboard.RECONNECT_DELAYS)
        dashboard.RECONNECT_DELAYS = (0.01,)
        trips = []

        def answer(url, operation, report=None):
            operation.keywords["publish"]({"coolant": 88.0, "speed": 90, "rpm": 2000, "injection": 20.0})
            trips.append(self.board.trips.current["id"])
            if len(trips) == 1:
                raise TimeoutError("sem resposta")

        dashboard.run_usb_operation = answer
        self.board.action("monitor_usb", {})
        deadline = time.monotonic() + 2
        while self.board.state()["busy"] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(trips), 2)
        self.assertEqual(trips[0], trips[1])

    def test_demonstration_never_reaches_the_saved_trips(self):
        self.board.action("odometer", {"km": 200000})
        self.board.action("demo", {})
        self.board.state()
        self.assertIsNone(self.board.trips.current)
        self.assertEqual(self.board.state()["odometer"]["km"], 200000)

    def test_a_new_trip_can_start_while_monitoring(self):
        release = Event()
        self.addCleanup(release.set)
        sample = {"coolant": 88.0, "speed": 90, "rpm": 2000, "injection": 20.0}
        published = Event()

        def answer(url, operation, report=None):
            operation.keywords["publish"](dict(sample))
            published.set()
            release.wait(2)

        dashboard.run_usb_operation = answer
        self.board.action("monitor_usb", {})
        self.assertTrue(published.wait(2))
        self.assertTrue(self.board.state()["trip_open"])
        self.board.action("trip", {"enabled": False})
        self.assertFalse(self.board.state()["trip_open"])

    def test_a_storage_failure_does_not_stop_monitoring(self):
        self.board.trips.path = self.log.parent / "missing" / "trips.db"
        state = self.monitor([{"coolant": 88.0, "speed": 90, "rpm": 2000}] * 2)
        self.assertEqual(state["connection"], "Monitorização USB terminada")
        self.assertIn("viagens", state["trip_error"])

    def test_a_damaged_trip_file_does_not_stop_the_dashboard(self):
        self.log.with_suffix(".viagens.db").write_bytes(b"not a database" * 100)
        board = dashboard.Dashboard(self.log)
        self.assertTrue(board.state()["trip_error"])


if __name__ == "__main__":
    unittest.main()
