import json
from pathlib import Path
import shutil
import subprocess
import unittest

import dashboard

SCRIPT = Path(__file__).with_name("web") / "gauges.js"


class GaugeSettingsTest(unittest.TestCase):
    def test_red_lines_can_be_changed_or_removed(self):
        self.assertEqual(dashboard.validated_preferences({})["rpm_max"], 4850)
        self.assertIsNone(dashboard.validated_preferences({"fuel_temp_max": None})["fuel_temp_max"])
        with self.assertRaises(ValueError):
            dashboard.validated_preferences({"rpm_max": "4850"})


@unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
class GaugeZoneTest(unittest.TestCase):
    def states(self, cases):
        """Return the zone of each (field, readings, changed preferences)."""
        cases = [(key, readings, {**dashboard.DEFAULT_PREFS, **prefs}) for key, readings, prefs in cases]
        code = SCRIPT.read_text(encoding="utf-8") + (
            f"\nconsole.log(JSON.stringify({json.dumps(cases)}.map(([key, readings, prefs]) =>"
            " gaugeState(key, readings[key], gaugeLimit(key, readings, prefs)))));")
        result = subprocess.run(["node", "-"], input=code, capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    def test_red_starts_where_the_alerts_start(self):
        self.assertEqual(self.states([
            ("coolant", {"coolant": 97}, {}), ("coolant", {"coolant": 103}, {}),
            ("coolant", {"coolant": 105}, {}), ("coolant", {"coolant": 105.1}, {}),
            ("boost", {"boost": 1.31}, {}), ("boost", {"boost": 1.31}, {"boost_max": 1.5}),
        ]), ["", "near", "near", "red", "red", ""])

    def test_battery_limit_depends_on_the_engine(self):
        self.assertEqual(self.states([
            ("battery", {"battery": 12.6, "rpm": 0}, {}), ("battery", {"battery": 12.6, "rpm": 750}, {}),
            ("battery", {"battery": 11.9}, {}), ("battery", {"battery": 12.6, "rpm": 750}, {"charging_min": None}),
        ]), ["", "red", "red", ""])

    def test_absolute_pressure_follows_the_boost_limit(self):
        self.assertEqual(self.states([
            ("map", {"map": 2.25, "ambient_pressure": 1.0}, {}), ("map", {"map": 2.25, "ambient_pressure": 0.9}, {}),
        ]), ["near", "red"])

    def test_missing_reading_or_limit_has_no_zone(self):
        self.assertEqual(self.states([
            ("rpm", {}, {}), ("rpm", {"rpm": 5000}, {"rpm_max": None}), ("maf", {"maf": 900}, {}),
        ]), ["", "", ""])


if __name__ == "__main__":
    unittest.main()
