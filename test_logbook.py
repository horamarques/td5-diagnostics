"""Fill-ups, services and saved SLABS readings."""

import tempfile
import unittest
from pathlib import Path

from td5_logbook import Logbook, corrected
from td5_trips import TripStore

START = 1_800_000_000.0
HOUR = 3600
DRIVE = {"speed": 90, "rpm": 2000, "fuel_lph": 9.0, "coolant": 88.0}


class LogbookCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "log.viagens.db"
        self.trips = TripStore(self.path)
        self.book = Logbook(self.trips)

    def drive(self, start, hours=2):
        """90 km and an estimated 9 L for each hour."""
        for offset in range(0, int(hours * HOUR) + 1, 50):
            self.trips.sample(DRIVE, start + offset)
        return start + hours * HOUR

    def fill(self, at, km, liters, full=True, now=None):
        self.book.add_fillup({"km": km, "liters": liters, "full": full, "at": at}, now or at)


class TrackedDistanceTests(LogbookCase):
    def test_part_of_a_trip_is_counted_by_its_points(self):
        self.drive(START, 2)
        km, liters = self.trips.tracked(START + HOUR, START + 5 * HOUR)
        self.assertAlmostEqual(km, 90, delta=0.5)
        self.assertAlmostEqual(liters, 9, delta=0.05)

    def test_nothing_recorded_gives_zero_without_creating_a_file(self):
        self.assertEqual(self.trips.tracked(START, START + HOUR), (0, 0))
        self.assertFalse(self.path.exists())


class FillupTests(LogbookCase):
    def test_two_full_tanks_give_the_correction(self):
        self.fill(START - 60, 200_000, 60)
        end = self.drive(START, 2)
        self.fill(end + 60, 200_180, 21.6)
        correction = self.book.correction()
        self.assertAlmostEqual(correction["factor"], 1.2, places=2)
        self.assertEqual(correction["intervals"], 1)
        last = self.book.fillups()[0]
        self.assertAlmostEqual(last["l100"], 12)
        self.assertAlmostEqual(last["estimated_l100"], 10, places=1)
        self.assertIsNone(last["problem"])

    def test_one_fillup_gives_no_correction(self):
        self.fill(START, 200_000, 60)
        self.assertIsNone(self.book.correction())

    def test_a_partial_fillup_counts_in_the_next_full_one(self):
        self.fill(START - 60, 200_000, 60)
        end = self.drive(START, 1)
        self.fill(end + 1, 200_090, 5, full=False)
        self.assertIsNone(self.book.correction())
        end = self.drive(end + 60, 1)
        self.fill(end + 60, 200_181, 16.7)
        self.assertAlmostEqual(self.book.fillups()[0]["liters_used"], 21.7)
        self.assertEqual(self.book.correction()["intervals"], 1)

    def test_kilometres_driven_without_the_app_stop_the_comparison(self):
        self.fill(START - 60, 200_000, 60)
        end = self.drive(START, 2)
        self.fill(end + 60, 200_400, 45)
        self.assertIsNone(self.book.correction())
        self.assertIn("45%", self.book.fillups()[0]["problem"])

    def test_a_few_missing_kilometres_do_not_change_the_result(self):
        self.fill(START - 60, 200_000, 60)
        end = self.drive(START, 2)
        self.fill(end + 60, 200_200, 24)
        self.assertAlmostEqual(self.book.correction()["factor"], 1.2, places=2)

    def test_short_distances_and_wild_results_are_not_used(self):
        self.fill(START - 60, 200_000, 60)
        end = self.drive(START, 0.5)
        self.fill(end + 1, 200_045, 6)
        self.assertIn("100 km", self.book.fillups()[0]["problem"])
        end = self.drive(end + 60, 2)
        self.fill(end + 60, 200_225, 90)
        self.assertIn("litros", self.book.fillups()[0]["problem"])
        self.assertIsNone(self.book.correction())

    def test_only_the_latest_three_comparisons_count(self):
        at, km = START, 200_000
        self.fill(at - 60, km, 60)
        for liters in (30, 18, 18, 18):
            at, km = self.drive(at + 700, 2), km + 180
            at += 60
            self.fill(at, km, liters)
        correction = self.book.correction()
        self.assertEqual(correction["intervals"], 3)
        self.assertAlmostEqual(correction["factor"], 1.0, places=2)

    def test_a_fillup_also_sets_the_total_kilometres(self):
        self.fill(START, 200_000, 60)
        self.assertEqual(self.trips.odometer()["km"], 200_000)

    def test_a_fillup_entered_later_keeps_the_kilometres_driven_since(self):
        end = self.drive(START, 2)
        self.fill(START + HOUR, 200_000, 60, now=end)
        self.assertAlmostEqual(self.trips.odometer()["km"], 200_090, delta=0.5)

    def test_an_older_fillup_does_not_replace_a_newer_odometer_reading(self):
        self.trips.set_odometer(200_500, START + HOUR)
        self.fill(START, 200_000, 60, now=START + 2 * HOUR)
        self.assertEqual(self.trips.odometer()["km"], 200_500)

    def test_impossible_entries_are_refused(self):
        self.fill(START, 200_000, 60)
        for changes in ({"km": 199_000}, {"liters": 0}, {"liters": 500}, {"liters": "60"},
                        {"at": START + 10 * HOUR}, {"at": None}, {"full": "yes"}, {"km": True},
                        {"at": START}):
            entry = {"km": 200_100, "liters": 60, "full": True, "at": START + 1, **changes}
            with self.assertRaises(ValueError, msg=changes):
                self.book.add_fillup(entry, START + HOUR)
        self.assertEqual(len(self.book.fillups()), 1)

    def test_deleting_a_fillup_removes_its_effect(self):
        self.fill(START - 60, 200_000, 60)
        end = self.drive(START, 2)
        self.fill(end + 60, 200_180, 21.6)
        self.book.delete("fillups", self.book.fillups()[0]["id"])
        self.assertIsNone(self.book.correction())
        with self.assertRaises(ValueError):
            self.book.delete("fillups", 99)
        with self.assertRaises(ValueError):
            self.book.delete("trips", 1)

    def test_correction_changes_only_fuel(self):
        values = {"speed": 90, "fuel_lph": 10.0, "trip_l100": None, "coolant": 88.0}
        self.assertEqual(corrected(values, {"factor": 1.1}),
                         {"speed": 90, "fuel_lph": 11.0, "trip_l100": None, "coolant": 88.0})
        self.assertEqual(corrected(values, None), values)

    def test_csv_export(self):
        self.fill(START, 200_000, 60.5)
        lines = self.book.export_fillups().decode().splitlines()
        self.assertTrue(lines[0].startswith("data_utc,km,litros,deposito_cheio"))
        self.assertIn(",200000,60.5,sim", lines[1])


class ServiceTests(LogbookCase):
    def add(self, **changes):
        self.book.add_service({"name": "Óleo", "interval_km": 10_000, "last_km": 195_000, **changes}, START)

    def test_remaining_distance_follows_the_total(self):
        self.trips.set_odometer(200_000, START)
        self.add()
        service = self.book.services()[0]
        self.assertEqual((service["due_km"], service["remaining_km"]), (205_000, 5_000))
        self.assertEqual(self.book.reminders(), [])

    def test_a_service_close_to_its_limit_is_announced(self):
        self.trips.set_odometer(204_600, START)
        self.add()
        self.assertEqual(self.book.reminders(), [{"name": "Óleo", "remaining_km": 400}])

    def test_a_late_service_has_a_negative_distance(self):
        self.trips.set_odometer(205_200, START)
        self.add()
        self.assertEqual(self.book.reminders()[0]["remaining_km"], -200)

    def test_without_an_odometer_value_nothing_is_announced(self):
        self.add()
        self.assertIsNone(self.book.services()[0]["remaining_km"])
        self.assertEqual(self.book.reminders(), [])

    def test_a_service_starts_at_the_current_total_when_no_distance_is_given(self):
        self.trips.set_odometer(200_000, START)
        self.add(last_km=None)
        self.assertEqual(self.book.services()[0]["due_km"], 210_000)

    def test_without_total_or_distance_it_is_refused(self):
        with self.assertRaises(ValueError):
            self.add(last_km=None)

    def test_marking_it_done_restarts_the_count_and_keeps_the_history(self):
        self.trips.set_odometer(204_900, START)
        self.add()
        self.book.service_done({"id": 1, "km": None}, START + HOUR)
        service = self.book.services()[0]
        self.assertEqual(service["due_km"], 214_900)
        self.assertEqual([entry["km"] for entry in service["history"]], [204_900, 195_000])
        with self.assertRaises(ValueError):
            self.book.service_done({"id": 1, "km": 200_000}, START + HOUR)
        with self.assertRaises(ValueError):
            self.book.service_done({"id": 9, "km": 205_000}, START + HOUR)

    def test_impossible_services_are_refused(self):
        for changes in ({"name": " "}, {"name": 3}, {"name": "x" * 81}, {"interval_km": 0},
                        {"interval_km": 900_000}, {"last_km": -1}, {"interval_km": True}):
            with self.assertRaises(ValueError, msg=changes):
                self.add(**changes)

    def test_deleting_a_service_removes_its_history(self):
        self.add()
        self.book.delete("services", 1)
        self.assertEqual(self.book.services(), [])
        self.add()
        self.assertEqual(len(self.book.services()[0]["history"]), 1)


def reading(logged, current=(), heights=(26, 26)):
    def block(bits):
        return {"raw": "", "faults": [{"byte": byte, "bit": bit, "text": ""} for byte, bit in bits]}
    return {"logged_faults": block(logged), "current_faults": block(current),
            "heights": [{"left": heights[0], "right": heights[1]}], "engine": [{"battery_v": 12.4}]}


class SlabsHistoryTests(LogbookCase):
    def test_readings_survive_a_restart(self):
        self.book.add_slabs(reading([(14, 0)]), START)
        again = Logbook(TripStore(self.path))
        self.assertEqual(again.latest_slabs()["logged_faults"]["faults"][0]["byte"], 14)
        self.assertEqual(len(again.slabs_history()), 1)

    def test_history_shows_what_appeared_and_what_left(self):
        self.book.add_slabs(reading([(14, 0), (14, 1)]), START)
        self.book.add_slabs(reading([(14, 1), (15, 4)], heights=(140, 142)), START + HOUR)
        newest, oldest = self.book.slabs_history()
        self.assertEqual((newest["appeared"], newest["gone"]), (["15.4"], ["14.0"]))
        self.assertEqual((newest["left"], newest["right"], newest["battery_v"]), (140, 142, 12.4))
        self.assertEqual(oldest["logged"], ["14.0", "14.1"])
        self.assertEqual(oldest["appeared"], [])

    def test_a_block_that_was_not_read_is_unknown_and_not_empty(self):
        self.book.add_slabs(reading([(14, 0)]), START)
        self.book.add_slabs({"logged_faults": None, "current_faults": None, "heights": []}, START + 1)
        self.book.add_slabs(reading([(14, 0)]), START + 2)
        newest, missing, _ = self.book.slabs_history()
        self.assertIsNone(missing["logged"])
        self.assertEqual(missing["gone"], [])
        self.assertEqual(newest["appeared"], [])

    def test_no_file_means_no_history(self):
        self.assertIsNone(self.book.latest_slabs())
        self.assertEqual(self.book.slabs_history(), [])
        self.assertFalse(self.path.exists())


class OldFileTests(LogbookCase):
    def test_a_file_from_the_previous_version_keeps_its_trips(self):
        self.drive(START, 1)
        self.trips.close()
        import sqlite3
        with sqlite3.connect(self.path) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        db.close()
        self.assertEqual(tables, {"trips", "points", "odometer"})
        self.fill(START + 2 * HOUR, 200_000, 60)
        self.assertEqual(len(self.trips.trips()), 1)
        self.assertEqual(len(self.book.fillups()), 1)


if __name__ == "__main__":
    unittest.main()
