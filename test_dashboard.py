import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event, Thread
from urllib.request import urlopen

import dashboard

READING = {"keywords": "57 8F", "current_faults": {"raw": "00", "faults": []},
           "heights": [{"raw": "1A 1A 0F 0F", "left": 26, "right": 26}],
           "frames": ["0.000 TX 81 29 F7 81 22"]}


class SlabsDashboardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.board = dashboard.Dashboard(Path(folder.name) / "log.csv")
        self.addCleanup(setattr, dashboard, "run_usb_operation", dashboard.run_usb_operation)

    def wait_until_idle(self):
        deadline = time.monotonic() + 2
        while self.board.state()["busy"] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(self.board.state()["busy"])

    def test_read_slabs_publishes_the_reading_without_the_frames(self):
        calls = []

        def answer(url, operation, report=None):
            calls.append((url, operation.keywords))
            report("0.000 TX 81 29 F7 81 22")
            return dict(READING)

        dashboard.run_usb_operation = answer
        self.board.action("read_slabs", {})
        self.wait_until_idle()
        state = self.board.state()
        self.assertEqual(state["connection"], "SLABS lido")
        self.assertEqual(state["slabs"]["heights"], READING["heights"])
        self.assertEqual(state["slabs"]["source"], "usb")
        self.assertNotIn("frames", state["slabs"])
        self.assertIn("0.000 TX 81 29 F7 81 22", state["detail"])
        url, options = calls[0]
        self.assertEqual(url, dashboard.DEFAULT_USB_URL)
        # The dashboard only reads. It must not ask for any routine.
        self.assertFalse({"compressor_test", "raise_pulses"} & set(options))
        self.assertTrue(options["abs_inputs"] and options["identity"])

    def test_failed_read_clears_the_previous_reading_and_reports_the_error(self):
        dashboard.run_usb_operation = lambda url, operation, report=None: dict(READING)
        self.board.action("read_slabs", {})
        self.wait_until_idle()

        def fail(url, operation, report=None):
            raise RuntimeError("A SLABS não respondeu")

        dashboard.run_usb_operation = fail
        self.board.action("read_slabs", {})
        self.wait_until_idle()
        state = self.board.state()
        self.assertIsNone(state["slabs"])
        self.assertEqual(state["connection"], "Falha ao ler o SLABS · A SLABS não respondeu")

    def test_read_slabs_is_refused_while_another_usb_operation_runs(self):
        release = Event()

        def block(url, operation, report=None):
            release.wait(2)
            return dict(READING)

        dashboard.run_usb_operation = block
        self.board.action("read_slabs", {})
        with self.assertRaises(ValueError):
            self.board.action("read_slabs", {})
        release.set()
        self.wait_until_idle()


class PreferenceTests(unittest.TestCase):
    def test_expected_faults_are_normalised(self):
        prefs = dashboard.validated_preferences({"expected_faults": "05-7, 01-7 05-7"})
        self.assertEqual(prefs["expected_faults"], "01-7 05-7")

    def test_malformed_expected_faults_are_refused(self):
        for value in ("1-7", "01-9", "MAF", 17, "01-7 " * 80):
            with self.assertRaises(ValueError):
                dashboard.validated_preferences({"expected_faults": value})

    def test_auto_record_choice_is_validated(self):
        self.assertEqual(dashboard.validated_preferences({})["auto_record"], "yes")
        with self.assertRaises(ValueError):
            dashboard.validated_preferences({"auto_record": "sometimes"})


class AutoRecordTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.board = dashboard.Dashboard(Path(folder.name) / "log.csv")
        self.release = Event()
        self.addCleanup(self.release.set)
        self.addCleanup(setattr, dashboard, "run_usb_operation", dashboard.run_usb_operation)
        dashboard.run_usb_operation = lambda url, operation, report=None: self.release.wait(2)

    def test_monitoring_starts_recording_by_default(self):
        self.board.action("monitor_usb", {})
        self.assertTrue(self.board.state()["recording"])

    def test_monitoring_leaves_recording_off_when_disabled(self):
        self.board.preferences = dashboard.validated_preferences({"auto_record": "no"})
        self.board.action("monitor_usb", {})
        self.assertFalse(self.board.state()["recording"])

class LiveHeightDashboardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.board = dashboard.Dashboard(Path(folder.name) / "log.csv")
        self.addCleanup(setattr, dashboard, "run_usb_operation", dashboard.run_usb_operation)
        self.sent = []

        def operation(url, operation, report=None):
            options = operation.keywords
            self.sent.append(operation.func)
            options["publish"]({"left": 140, "right": 150})
            options["stop"].wait(2)

        dashboard.run_usb_operation = operation

    def wait_for(self, check):
        deadline = time.monotonic() + 2
        while not check(self.board.state()) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(check(self.board.state()))

    def test_live_heights_run_until_stopped_and_block_other_usb_work(self):
        self.board.action("monitor_heights", {})
        self.wait_for(lambda state: state["heights"]["sample"])
        self.assertTrue(self.board.state()["heights"]["active"])
        self.assertFalse(self.board.state()["monitoring"])
        for name in ("monitor_usb", "read_slabs", "monitor_heights"):
            with self.assertRaises(ValueError):
                self.board.action(name, {})
        self.board.action("stop_heights", {})
        self.wait_for(lambda state: not state["busy"])
        state = self.board.state()
        self.assertFalse(state["heights"]["active"])
        self.assertEqual(state["heights"]["sample"]["left"], 140)
        # The dashboard only reads.
        self.assertEqual(self.sent, [dashboard.watch_heights])
        with self.assertRaises(ValueError):
            self.board.action("set_height", {"left": 150})

    def test_calibration_uses_the_live_reading(self):
        with self.assertRaises(ValueError):
            self.board.action("calibrate_height", {"left_mm": 470, "right_mm": 480})
        self.board.action("monitor_heights", {})
        self.wait_for(lambda state: state["heights"]["sample"])
        self.board.action("calibrate_height", {"left_mm": 470, "right_mm": None})
        sample = self.board.state()["heights"]["sample"]
        self.assertEqual((sample["left_mm"], sample["right_mm"]), (470, None))
        self.board.action("clear_height_calibration", {})
        self.assertIsNone(self.board.state()["heights"]["sample"]["left_mm"])
        self.board.action("stop_heights", {})

    def test_failure_ends_the_live_reading_and_reports_it(self):
        def fail(url, operation, report=None):
            raise RuntimeError("A SLABS não respondeu")

        dashboard.run_usb_operation = fail
        self.board.action("monitor_heights", {})
        self.wait_for(lambda state: not state["busy"])
        state = self.board.state()
        self.assertFalse(state["heights"]["active"])
        self.assertIn("A SLABS não respondeu", state["connection"])

    def test_a_single_slabs_reading_also_updates_the_height(self):
        dashboard.run_usb_operation = lambda url, operation, report=None: dict(READING)
        self.board.action("read_slabs", {})
        self.wait_for(lambda state: not state["busy"])
        self.assertEqual(self.board.state()["heights"]["sample"]["implausible"], ["left", "right"])


class LogbookDashboardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = Path(folder.name) / "log.csv"
        self.board = dashboard.Dashboard(self.log)
        self.addCleanup(setattr, dashboard, "run_usb_operation", dashboard.run_usb_operation)

    def wait_until_idle(self):
        deadline = time.monotonic() + 2
        while self.board.state()["busy"] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(self.board.state()["busy"])

    def monitor(self, *samples):
        dashboard.run_usb_operation = lambda url, operation, report=None: [
            operation.keywords["publish"](dict(values)) for values in samples]
        self.board.action("monitor_usb", {})
        self.wait_until_idle()

    def test_a_fillup_and_a_service_reach_the_page(self):
        self.board.action("fillup", {"km": 200_000, "liters": 60, "full": True, "at": None})
        self.board.action("add_service", {"name": "Óleo", "interval_km": 400, "last_km": None})
        state = self.board.state()
        self.assertEqual(state["odometer"]["km"], 200_000)
        self.assertIsNone(state["fuel_correction"])
        self.assertEqual(state["service_reminders"], [{"name": "Óleo", "remaining_km": 400}])
        book = self.board.logbook_lists()
        self.assertEqual((len(book["fillups"]), len(book["services"])), (1, 1))
        before = state["logbook_revision"]
        self.board.action("service_done", {"id": 1, "km": 200_100})
        self.board.action("delete_record", {"kind": "fillups", "id": 1})
        self.assertNotEqual(self.board.state()["logbook_revision"], before)
        self.assertEqual(self.board.logbook_lists()["fillups"], [])

    def test_the_correction_changes_what_is_shown_and_not_what_is_recorded(self):
        self.board.logbook.correction = lambda: {"factor": 2.0, "intervals": 1}
        self.monitor({"coolant": 88.0, "speed": 90, "rpm": 2000, "injection": 20.0})
        raw = round(20 * 2000 * 5 * 60 / (2 * 1e6 * dashboard.DIESEL_KG_PER_L), 2)
        self.assertAlmostEqual(self.board.state()["live_sample"]["fuel_lph"], 2 * raw)
        self.assertEqual(self.board.live_sample["fuel_lph"], raw)
        self.assertIn(str(raw), self.log.read_text(encoding="utf-8"))
        self.assertAlmostEqual(self.board.live_series()["samples"][0][-1], 2 * raw)

    def test_saved_trips_show_the_corrected_fuel(self):
        self.board.trips.trips = lambda: [{"liters": 10.0, "l100": 8.0, "km": 125}]
        self.board.trips.points = lambda trip: [{"minute": 0, "speed": 90, "fuel_lph": 7.0}]
        self.board.logbook.correction = lambda: {"factor": 1.1, "intervals": 1}
        self.assertEqual(self.board.trip_history(), [{"liters": 11.0, "l100": 8.8, "km": 125}])
        self.assertEqual(self.board.trip_points(1)[0]["fuel_lph"], 7.7)

    def test_the_demonstration_is_not_corrected(self):
        self.board.logbook.correction = lambda: {"factor": 2.0, "intervals": 1}
        self.board.action("demo", {})
        self.board.state()
        row = self.board.history[-1]
        self.assertEqual(self.board.live_series()["samples"][-1][-1], row["fuel_lph"])

    def test_slabs_readings_are_kept_after_a_restart(self):
        dashboard.run_usb_operation = lambda url, operation, report=None: {
            **READING, "logged_faults": {"raw": "", "faults": [{"byte": 14, "bit": 0, "text": ""}]}}
        self.board.action("read_slabs", {})
        self.wait_until_idle()
        again = dashboard.Dashboard(self.log)
        slabs = again.state()["slabs"]
        self.assertEqual(slabs["logged_faults"]["faults"][0]["byte"], 14)
        self.assertTrue(slabs["time"])
        self.assertNotIn("frames", slabs)
        self.assertEqual(len(again.logbook_lists()["slabs"]), 1)

    def test_a_reading_is_shown_even_when_it_cannot_be_saved(self):
        self.board.trips.path = self.log.parent / "missing" / "trips.db"
        dashboard.run_usb_operation = lambda url, operation, report=None: dict(READING)
        self.board.action("read_slabs", {})
        self.wait_until_idle()
        state = self.board.state()
        self.assertIsNotNone(state["slabs"])
        self.assertIn("não ficou guardada", state["connection"])

    def test_notes_are_shown_again_after_a_restart(self):
        self.board.action("note", {"note": "Fole esquerdo trocado"})
        self.assertEqual(self.board.logbook_lists()["notes"][0]["note"], "Fole esquerdo trocado")
        again = dashboard.Dashboard(self.log)
        self.assertEqual(again.logbook_lists()["notes"][0]["note"], "Fole esquerdo trocado")

    def test_a_damaged_file_does_not_stop_the_dashboard(self):
        self.log.with_suffix(".viagens.db").write_bytes(b"not a database" * 100)
        state = dashboard.Dashboard(self.log).state()
        self.assertTrue(state["trip_error"])
        self.assertEqual(state["service_reminders"], [])

    def test_live_series_returns_only_what_the_page_is_missing(self):
        self.monitor({"coolant": 80.0, "rpm": 900}, {"coolant": 81.0, "rpm": 900})
        first = self.board.live_series()
        self.assertEqual([row[1] for row in first["samples"]], [80.0, 81.0])
        self.assertEqual(first["fields"][:2], ["time", "coolant"])
        self.assertIsNone(first["samples"][0][first["fields"].index("speed")])
        newer = self.board.live_series(first["series"], first["samples"][0][0])
        self.assertEqual([row[1] for row in newer["samples"]], [81.0])
        self.assertEqual(self.board.live_series(first["series"], first["samples"][1][0])["samples"], [])
        self.assertEqual(len(self.board.live_series("other", first["samples"][1][0])["samples"]), 2)
        self.board.action("demo", {})
        self.assertNotEqual(self.board.live_series()["series"], first["series"])

    def test_live_series_forgets_old_samples(self):
        self.board.add_live({"coolant": 80.0}, 1000.0)
        self.board.add_live({"coolant": 81.0}, 1000.0 + dashboard.LIVE_SECONDS + 1)
        self.assertEqual([row[1] for row in self.board.live_series()["samples"]], [81.0])


class PageTests(unittest.TestCase):
    """The address of every page and list, through the real local server."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        board = dashboard.Dashboard(Path(folder.name) / "log.csv")
        self.server = dashboard.ThreadingHTTPServer(("127.0.0.1", 0), dashboard.handler_for(board))
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        Thread(target=self.server.serve_forever, daemon=True).start()

    def get(self, path):
        with urlopen(f"http://127.0.0.1:{self.server.server_port}{path}", timeout=5) as reply:
            return reply.read().decode()

    def test_every_local_file_used_by_the_pages_is_served(self):
        for page in ("/", "/conducao"):
            for path in re.findall(r'(?:src|href)="(/[^"]*)"', self.get(page)):
                self.assertTrue(self.get(path) or path.startswith("/api/"), path)

    def test_every_tab_has_its_panel_and_every_reading_has_a_source(self):
        page = self.get("/")
        panels = re.findall(r'<div id="([^"]+)" role="tabpanel" aria-labelledby="([^"]+)"', page)
        tabs = re.findall(r'<button id="([^"]+)" role="tab" [^>]*aria-controls="([^"]+)"', page)
        self.assertEqual(sorted(tabs), sorted((tab, panel) for panel, tab in panels))
        self.assertEqual(sorted(re.findall(r'data-group="([^"]+)"', page)),
                         sorted(re.findall(r'<div id="([^"]+)" class="subtabs"', page)))
        self.assertNotIn("<dd>—</dd>", page)

    def test_lists_and_exports(self):
        self.assertEqual(json.loads(self.get("/api/logbook")),
                         {"fillups": [], "services": [], "slabs": [], "notes": []})
        self.assertIn("data_utc", self.get("/api/fillups.csv"))
        self.assertEqual(json.loads(self.get("/api/slabs.json")), [])
        self.assertEqual(json.loads(self.get("/api/live?series=1&after=5"))["samples"], [])


if __name__ == "__main__":
    unittest.main()
