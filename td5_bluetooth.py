"""Find Bluetooth ELM adapters and check their local AT command channel."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

TIMEOUT = 8
IDENTIFY = b"ATI\r"
BLE_UART_PROFILES = (
    ("0000fff2-0000-1000-8000-00805f9b34fb", "0000fff1-0000-1000-8000-00805f9b34fb"),
    ("0000ffe1-0000-1000-8000-00805f9b34fb", "0000ffe1-0000-1000-8000-00805f9b34fb"),
    ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
)


async def scan_ble() -> list[tuple[str, str]]:
    from bleak import BleakScanner

    devices = await BleakScanner.discover(timeout=TIMEOUT)
    return sorted((device.address, device.name or "Unnamed device") for device in devices)


def scan_serial() -> list[str]:
    return sorted(
        str(port)
        for port in Path("/dev").glob("cu.*")
        if port.name != "cu.Bluetooth-Incoming-Port"
    )


def parse_identification(reply: bytes) -> str:
    body, prompt, _ = reply.partition(b">")
    if not prompt:
        raise TimeoutError("Timed out waiting for the adapter prompt")
    lines = body.decode("ascii", errors="replace").splitlines()
    for line in lines:
        line = line.strip()
        if line.upper().startswith(("ELM327", "STN", "OBDLINK", "OBDII", "OBD-II")):
            return line
    raise ValueError(f"Unexpected ATI reply: {body!r}")


def identify_serial(path: str, baud: int) -> str:
    from serial import Serial

    with Serial(path, baud, timeout=TIMEOUT, write_timeout=TIMEOUT) as port:
        port.reset_input_buffer()
        port.write(IDENTIFY)
        return parse_identification(port.read_until(b">", size=4096))


@asynccontextmanager
async def ble_command_channel(device_id: str):
    from bleak import BleakClient

    async with BleakClient(device_id, timeout=TIMEOUT) as client:
        for write_uuid, notify_uuid in BLE_UART_PROFILES:
            tx = client.services.get_characteristic(write_uuid)
            rx = client.services.get_characteristic(notify_uuid)
            if (
                tx is not None
                and rx is not None
                and {"write", "write-without-response"}.intersection(tx.properties)
                and {"notify", "indicate"}.intersection(rx.properties)
            ):
                break
        else:
            raise ValueError("No supported BLE UART characteristics found")

        reply = bytearray()
        ready = asyncio.Event()

        def receive(_characteristic, data):
            reply.extend(data[: 4096 - len(reply)])
            if b">" in reply or len(reply) >= 4096:
                ready.set()

        try:
            await asyncio.wait_for(client.start_notify(rx, receive), TIMEOUT)
        except TimeoutError as error:
            raise TimeoutError("Timed out subscribing to adapter notifications") from error
        async def command(name: str) -> bytes:
            reply.clear()
            ready.clear()
            payload = name.encode("ascii") + b"\r"
            try:
                await asyncio.wait_for(
                    client.write_gatt_char(tx, payload, response="write" in tx.properties),
                    TIMEOUT,
                )
            except TimeoutError as error:
                raise TimeoutError(f"{name}: timed out sending the command") from error
            try:
                await asyncio.wait_for(ready.wait(), TIMEOUT)
            except TimeoutError as error:
                raise TimeoutError(f"{name}: timed out waiting for the adapter prompt") from error
            if b">" not in reply:
                raise ValueError(f"{name}: adapter reply exceeded 4096 bytes")
            return bytes(reply)

        yield command


async def identify_ble(device_id: str) -> str:
    async with ble_command_channel(device_id) as command:
        return parse_identification(await command("ATI"))
