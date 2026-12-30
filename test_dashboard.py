import tempfile
import time
import unittest
from pathlib import Path
from threading import Event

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


if __name__ == "__main__":
    unittest.main()
