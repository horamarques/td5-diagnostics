"""Decode Td5 coolant captures and probe the ECU via Bluetooth or USB."""

import argparse
import asyncio

from td5_bluetooth import ble_command_channel, identify_ble, identify_serial, scan_ble, scan_serial
from td5_probe import probe
from td5_sls import sensor_supply_status
from td5_usb import listen_kline, read_temperature_frame, run_usb_operation, run_usb_probe, scan_usb


def decode_coolant(frame: bytes) -> float:
    """Return coolant temperature in Celsius from a complete 0x1A reply."""
    if len(frame) != 20 or frame[0] != 0x12:
        raise ValueError("Expected a 20-byte Td5 temperature frame")
    if (sum(frame[:-1]) & 0xFF) != frame[-1]:
        raise ValueError("Invalid Td5 frame checksum")
    if frame[1:3] != b"\x61\x1a":
        raise ValueError("Expected a positive response for local identifier 0x1A")
    return (int.from_bytes(frame[3:5], "big") - 2732) / 10


async def probe_ble(
    device_id: str, *, slow: bool = False, explicit_tester: bool = False
) -> bool:
    async with ble_command_channel(device_id) as command:
        return await probe(
            command, lambda line: print(line, flush=True),
            slow=slow, explicit_tester=explicit_tester,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frame", nargs="?", help="Complete response frame as hexadecimal")
    bluetooth = parser.add_mutually_exclusive_group()
    bluetooth.add_argument(
        "--sls-supply", nargs=2, type=float, metavar=("LEFT_V", "RIGHT_V"),
        help="Check recorded SLS height-sensor supply voltages offline",
    )
    bluetooth.add_argument("--scan", choices=("ble", "classic"), help="List Bluetooth candidates")
    bluetooth.add_argument("--connect", metavar="DEVICE", help="BLE ID or paired serial port path")
    bluetooth.add_argument("--probe-td5", metavar="BLE_ID", help="Attempt Td5 K-line fast init")
    bluetooth.add_argument("--probe-td5-slow", metavar="BLE_ID", help="Try a 5-baud wake-up at address 0x81")
    bluetooth.add_argument("--scan-usb", action="store_true", help="List FT232R USB interfaces")
    bluetooth.add_argument("--listen-kline", metavar="FTDI_URL",
                           help="Capture UART traffic through a receive-only K-line interface")
    parser.add_argument("--listen-baud", type=int, default=10400)
    parser.add_argument("--listen-seconds", type=int, default=30)
    bluetooth.add_argument("--probe-usb", metavar="FTDI_URL", nargs="?",
                           const="ftdi://ftdi:232/1", help="Probe Td5 via a USB KKL cable")
    bluetooth.add_argument("--read-usb", metavar="FTDI_URL", nargs="?",
                           const="ftdi://ftdi:232/1", help="Read live coolant temperature over USB")
    parser.add_argument("--td5-tester-f7", action="store_true",
                        help="Set the adapter tester address to F7 for --probe-td5")
    parser.add_argument("--baud", type=int, default=38400, help="Classic serial baud rate")
    args = parser.parse_args()
    if args.td5_tester_f7 and not args.probe_td5:
        parser.error("--td5-tester-f7 requires --probe-td5")
    if args.sls_supply is not None:
        if args.frame is not None:
            parser.error("Specify either a frame or SLS supply voltages")
        try:
            readings = [
                (side, voltage, sensor_supply_status(voltage))
                for side, voltage in zip(("Esquerdo", "Direito"), args.sls_supply)
            ]
        except ValueError as error:
            parser.error(str(error))
        print("Alimentação dos sensores SLS (referência 4,7–5,6 V)")
        for side, voltage, status in readings:
            print(f"{side}: {voltage:g} V · {status}")
        return
    if args.scan_usb or args.probe_usb is not None or args.read_usb is not None or args.listen_kline:
        if args.frame is not None:
            parser.error("Specify either a frame or a USB operation")
        try:
            if args.scan_usb:
                scan_usb()
            elif args.listen_kline:
                if not 1200 <= args.listen_baud <= 115200 or not 1 <= args.listen_seconds <= 300:
                    parser.error("Specify 1200–115200 baud and 1–300 seconds for capture")
                run_usb_operation(args.listen_kline, lambda port, _bitbang, _uart, report:
                                  listen_kline(port, baud=args.listen_baud,
                                               duration=args.listen_seconds, report=report))
            elif args.read_usb is not None:
                frame = run_usb_operation(args.read_usb, read_temperature_frame)
                print(f"Coolant temperature: {decode_coolant(frame):.1f} °C")
            else:
                run_usb_probe(args.probe_usb)
        except ImportError as error:
            parser.exit(1, f"USB dependency unavailable: {error}. Install requirements-usb.txt.\n")
        except (OSError, RuntimeError, ValueError) as error:
            parser.exit(1, f"USB operation failed: {error}\n")
        return
    if args.scan or args.connect or args.probe_td5 or args.probe_td5_slow:
        if args.frame is not None:
            parser.error("Specify either a frame or a Bluetooth operation")
        try:
            if args.scan == "ble":
                devices = asyncio.run(scan_ble())
                for device_id, name in devices:
                    print(f"{device_id}  {name}")
                if not devices:
                    print("No BLE devices found")
            elif args.scan == "classic":
                ports = scan_serial()
                print("\n".join(ports) if ports else "No serial callout ports found")
            elif args.probe_td5 or args.probe_td5_slow:
                device = args.probe_td5_slow or args.probe_td5
                if not asyncio.run(probe_ble(
                    device, slow=bool(args.probe_td5_slow),
                    explicit_tester=args.td5_tester_f7,
                )):
                    parser.exit(2, "No valid Td5 StartCommunication frame was captured.\n")
                print("Received a valid Td5 StartCommunication reply.")
            else:
                if args.connect.startswith("/dev/"):
                    identity = identify_serial(args.connect, args.baud)
                else:
                    identity = asyncio.run(identify_ble(args.connect))
                print(f"Connected to adapter: {identity}")
        except ImportError as error:
            parser.exit(1, f"Bluetooth dependency unavailable: {error}. Install requirements-bluetooth.txt.\n")
        except (OSError, RuntimeError, ValueError) as error:
            parser.exit(1, f"Bluetooth operation failed: {str(error) or type(error).__name__}\n")
        except Exception as error:
            from bleak.exc import BleakError

            if not isinstance(error, BleakError):
                raise
            parser.exit(1, f"Bluetooth operation failed: {str(error) or type(error).__name__}\n")
        return
    if args.frame is None:
        parser.error("Provide a frame or a diagnostic operation")
    try:
        temperature = decode_coolant(bytes.fromhex(args.frame))
    except ValueError as error:
        parser.error(str(error))
    print(f"Coolant temperature: {temperature:.1f} °C")


if __name__ == "__main__":
    main()
