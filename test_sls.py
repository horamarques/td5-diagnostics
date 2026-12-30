import unittest

from td5_sls import sensor_supply_status


class SlsTests(unittest.TestCase):
    def test_reference_range_includes_endpoints(self):
        for voltage in (4.7, 5.0, 5.6):
            self.assertEqual(sensor_supply_status(voltage), "dentro da referência")

    def test_voltage_outside_reference(self):
        self.assertEqual(sensor_supply_status(4.6), "abaixo da referência")
        self.assertEqual(sensor_supply_status(5.7), "acima da referência")

    def test_invalid_measurements(self):
        for voltage in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                sensor_supply_status(voltage)
