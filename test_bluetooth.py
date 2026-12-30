import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from td5_bluetooth import identify_ble, identify_serial, scan_ble


class BluetoothTests(unittest.IsolatedAsyncioTestCase):
    async def test_scan_lists_device_name_and_id(self):
        device = SimpleNamespace(name="OBDII", address="adapter-id")
        scanner = SimpleNamespace(discover=AsyncMock(return_value=[device]))
        with patch.dict("sys.modules", {"bleak": SimpleNamespace(BleakScanner=scanner)}):
            self.assertEqual(await scan_ble(), [("adapter-id", "OBDII")])

    async def test_ble_collects_fragmented_reply(self):
        tx = SimpleNamespace(properties=["write-without-response"])
        rx = SimpleNamespace(properties=["notify"])
        client = MagicMock()
        client.__aenter__.return_value = client
        client.services.get_characteristic.side_effect = [tx, rx]
        callback = None

        async def subscribe(characteristic, handler):
            nonlocal callback
            self.assertIs(characteristic, rx)
            callback = handler

        async def write(characteristic, data, *, response):
            self.assertIs(characteristic, tx)
            self.assertEqual(data, b"ATI\r")
            self.assertFalse(response)
            callback(rx, b"ATI\rELM")
            callback(rx, b"327 v1.5\r>")

        client.start_notify = AsyncMock(side_effect=subscribe)
        client.write_gatt_char = AsyncMock(side_effect=write)
        with patch.dict("sys.modules", {"bleak": SimpleNamespace(BleakClient=MagicMock(return_value=client))}):
            self.assertEqual(await identify_ble("adapter-id"), "ELM327 v1.5")
        client.__aexit__.assert_awaited_once()

    def test_serial_identifies_and_closes(self):
        port = MagicMock()
        port.__enter__.return_value = port
        port.read_until.return_value = b"ATI\rELM327 v1.5\r>"
        serial = SimpleNamespace(Serial=MagicMock(return_value=port))
        with patch.dict("sys.modules", {"serial": serial}):
            self.assertEqual(identify_serial("/dev/cu.OBDII", 38400), "ELM327 v1.5")
        port.write.assert_called_once_with(b"ATI\r")
        port.__exit__.assert_called_once()

    def test_serial_requires_complete_reply(self):
        port = MagicMock()
        port.__enter__.return_value = port
        port.read_until.return_value = b"ELM327 v1.5"
        serial = SimpleNamespace(Serial=MagicMock(return_value=port))
        with patch.dict("sys.modules", {"serial": serial}), self.assertRaises(TimeoutError):
            identify_serial("/dev/cu.OBDII", 38400)
