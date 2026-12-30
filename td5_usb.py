"""Td5 K-line handshake through an FT232RL USB KKL cable."""

import re
from contextlib import contextmanager
from datetime import date
from time import monotonic, sleep

START = bytes.fromhex("81 13 F7 81 0C")
DIAGNOSTIC = bytes.fromhex("02 10 A0 B2")
REQUEST_SEED = bytes.fromhex("02 27 01 2A")
TEMPERATURES = bytes.fromhex("02 21 1A 3D")
STOP_DIAGNOSTIC = bytes.fromhex("01 20 21")
STOP = bytes.fromhex("01 82 83")


def read_exact(port, size: int) -> bytes:
    deadline = monotonic() + 2
    data = bytearray()
    while len(data) < size and monotonic() < deadline:
        data.extend(port.read_data_bytes(size - len(data), attempt=1))
    if len(data) != size:
        detail = data.hex(" ").upper() or "no bytes"
        raise TimeoutError(f"Expected {size} K-line bytes, received {detail}")
    return bytes(data)


def exchange(port, request: bytes, report) -> bytes:
    report(f"TX {request.hex(' ').upper()}")
    for index, value in enumerate(request):
        if index:
            sleep(0.005)
        port.write_data(bytes((value,)))

    first = read_exact(port, 1)
    if first == request[:1]:
        candidate = first + read_exact(port, len(request) - 1)
        if candidate == request:
            first = read_exact(port, 1)
        elif request in (STOP, STOP_DIAGNOSTIC):
            report(f"RX {candidate.hex(' ').upper()}")
            return candidate
        else:
            raise ValueError(f"Unexpected K-line echo: {candidate.hex(' ').upper()}")

    if not 1 <= first[0] <= 63:
        raise ValueError(f"Unexpected Td5 frame length byte: {first.hex().upper()}")
    reply = first + read_exact(port, first[0] + 1)
    report(f"RX {reply.hex(' ').upper()}")
    return reply


def wake_ecu(port, bitbang, uart):
    port.purge_buffers()
    port.set_bitmode(0x01, bitbang)
    try:
        port.write_data(b"\x00")
        sleep(0.022)
        port.write_data(b"\x01")
        sleep(0.025)
    finally:
        port.set_bitmode(0x00, uart)
    port.set_baudrate(10400)
    port.set_line_property(8, 1, "N")
    sleep(0.050)
    port.purge_buffers()

def close_diagnostics(port, report):
    sleep(0.055)
    try:
        if exchange(port, STOP_DIAGNOSTIC, report) != bytes.fromhex("01 60 61"):
            report("ECU did not confirm StopDiagnosticSession")
    except (OSError, ValueError) as error:
        report(f"StopDiagnosticSession failed: {error}")


@contextmanager
def usb_session(port, bitbang, uart, report, *, diagnostic=False):
    wake_ecu(port, bitbang, uart)
    reply = exchange(port, START, report)
    if (sum(reply[:-1]) & 0xFF) != reply[-1]:
        raise ValueError("Invalid StartCommunication checksum")
    if reply == bytes.fromhex("03 7F 81 10 13"):
        report("StartCommunication rejected (0x10); trying to close the previous session.")
        close_diagnostics(port, report)
        sleep(0.055)
        if exchange(port, STOP, report) != bytes.fromhex("01 C2 C3"):
            raise ValueError("A ECU recusou encerrar a sessão anterior. Desliga a ignição durante 10 segundos.")
        sleep(1)
        wake_ecu(port, bitbang, uart)
        reply = exchange(port, START, report)
        if reply == bytes.fromhex("03 7F 81 10 13"):
            raise ValueError("A ECU recusou a nova sessão (0x10). Desliga a ignição durante 10 segundos.")
        if (sum(reply[:-1]) & 0xFF) != reply[-1]:
            raise ValueError("Invalid StartCommunication checksum")
    if reply[:2] != b"\x03\xC1":
        raise ValueError("ECU did not accept StartCommunication")

    report(f"Td5 StartCommunication accepted. Keywords: {reply[2:4].hex(' ').upper()}")
    operation_failed = True
    diagnostic_started = False
    try:
        if diagnostic:
            enter_diagnostics(port, report)
            diagnostic_started = True
            authenticate_diagnostics(port, report)
        yield reply[2:4]
        operation_failed = False
    finally:
        if diagnostic_started:
            close_diagnostics(port, report)
        sleep(0.055)
        try:
            stop_reply = exchange(port, STOP, report)
            if stop_reply != bytes.fromhex("01 C2 C3"):
                raise ValueError("ECU did not confirm StopCommunication")
        except (OSError, ValueError) as error:
            if not diagnostic and not operation_failed:
                raise
            report(f"StopCommunication failed: {error}")


def probe_usb(port, bitbang, uart, report) -> bytes:
    with usb_session(port, bitbang, uart, report) as keywords:
        return keywords


def diagnostic_key(seed: int) -> bytes:
    """Calculate the Td5 diagnostic session response from the ECU challenge."""
    # Algorithm reference: https://github.com/pajacobson/td5keygen
    rounds = 1 + sum(((seed >> bit) & 1) << index
                     for index, bit in enumerate((0, 4, 7, 15)))
    for _ in range(rounds):
        feedback = sum((seed >> bit) & 1 for bit in (1, 2, 8, 9)) % 2
        low_bit = int(seed & 0x2008 != 0x2008)
        seed = ((seed >> 1) & 0x7FFE) | (feedback << 15) | low_bit
    return seed.to_bytes(2, "big")


def authenticate_diagnostics(port, report) -> None:
    sleep(0.055)
    reply = exchange(port, REQUEST_SEED, report)
    if len(reply) != 6 or reply[:3] != b"\x04\x67\x01" or sum(reply[:-1]) & 0xFF != reply[-1]:
        raise ValueError("ECU did not return a valid diagnostic challenge")
    challenge = int.from_bytes(reply[3:5], "big")
    if challenge == 0:
        return
    request = b"\x04\x27\x02" + diagnostic_key(challenge)
    request += bytes((sum(request) & 0xFF,))
    sleep(0.055)
    reply = exchange(port, request, lambda _: None)
    if reply != bytes.fromhex("02 67 02 6B"):
        raise ValueError(f"ECU did not accept diagnostic authentication: {reply.hex(' ').upper()}")
    report("Td5 diagnostic authentication accepted")


def enter_diagnostics(port, report):
    sleep(0.055)
    reply = exchange(port, DIAGNOSTIC, report)
    if reply != bytes.fromhex("01 50 51"):
        raise ValueError(f"Unexpected StartDiagnosticSession reply: {reply.hex(' ').upper()}")


def request_temperature(port, report):
    reply = exchange(port, TEMPERATURES, report)
    if len(reply) == 5 and reply[:3] == b"\x03\x7f\x21" and sum(reply[:-1]) & 0xFF == reply[-1]:
        raise ValueError(f"ECU rejected the temperature request (0x{reply[3]:02X})")
    return reply


def read_temperature_frame(port, bitbang, uart, report) -> bytes:
    with usb_session(port, bitbang, uart, report, diagnostic=True):
        sleep(0.055)
        return request_temperature(port, report)


ENGINE_FAULT_REQUEST = bytes.fromhex("02 21 3B 5E")


def decode_engine_faults(frame: bytes) -> list[str]:
    # Map the bitmap positions to the Td5 byte-bit fault numbering.
    # Reference: EA2EGA/Ekaitza_Itzali, main_menu.py, get_faults and fault_code_text.
    if (len(frame) not in (39, 40) or frame[0] != len(frame) - 2
            or frame[1:3] != b"\x61\x3b" or (sum(frame[:-1]) & 0xFF) != frame[-1]):
        raise ValueError(f"Resposta de falhas do motor inválida · {frame.hex(' ').upper()}")
    return [f"{index + 1:02d}-{bit + 1}"
            for index, value in enumerate(frame[3:-1])
            for bit in range(8) if value & (1 << bit)]


def read_engine_fault_frame(port, bitbang, uart, report) -> bytes:
    with usb_session(port, bitbang, uart, report, diagnostic=True):
        sleep(0.055)
        return exchange(port, ENGINE_FAULT_REQUEST, report)


# StartRoutine 0xDD with 18 zero bytes erases the fault memory. The ECU answers 02 71 DD 50.
# Reference: EA2EGA/Ekaitza_Itzali, main_menu.py (Clear Faults).
CLEAR_ENGINE_FAULTS = bytes.fromhex("14 31 DD" + " 00" * 18 + " 22")
CLEAR_ENGINE_FAULTS_OK = bytes.fromhex("02 71 DD 50")


def clear_engine_faults(port, bitbang, uart, report):
    """Erase the engine fault memory. Returns the fault frames read before and after."""
    with usb_session(port, bitbang, uart, report, diagnostic=True):
        sleep(0.055)
        before = exchange(port, ENGINE_FAULT_REQUEST, report)
        decode_engine_faults(before)  # A bad reading stops here, before anything is erased.
        sleep(0.055)
        reply = exchange(port, CLEAR_ENGINE_FAULTS, report)
        if reply != CLEAR_ENGINE_FAULTS_OK:
            raise ValueError(f"A ECU não confirmou a limpeza das falhas · {reply.hex(' ').upper()}")
        sleep(0.5)
        after = exchange(port, ENGINE_FAULT_REQUEST, report)
        decode_engine_faults(after)
        return before, after


def read_engine_fault_snapshot(port, bitbang, uart, report):
    with usb_session(port, bitbang, uart, report, diagnostic=True):
        sleep(0.055)
        frame = exchange(port, ENGINE_FAULT_REQUEST, report)
        codes = decode_engine_faults(frame)
        values = {}
        for pid, name, size, scale in ENGINE_PIDS:
            if name not in ("rpm", "battery"):
                continue
            sleep(0.055)
            try:
                reply = exchange(port, bytes((2, 0x21, pid, (0x23 + pid) & 255)), report)
            except (TimeoutError, ValueError) as error:
                report(f"PID {pid:02X}: {error}")
                break
            values.update(decode_engine_pid(reply, pid, name, size, scale))
        return frame, codes, values


def decode_engine_identity(vin_frame, map_frame, part_frame=b""):
    def payload(frame, header):
        if len(frame) >= 4 and frame[0] == len(frame) - 2 and frame[1:3] == header and (sum(frame[:-1]) & 255) == frame[-1]:
            return frame[3:-1]
        return b""

    identity = {}
    vin_data = payload(vin_frame, b"\x5a\x87")
    ascii_vin = vin_data[:17].decode("ascii", errors="replace")
    packed_suffix = vin_data[11:14].hex()
    packed_vin = vin_data[:11].decode("ascii", errors="replace") + packed_suffix
    for vin in (ascii_vin, packed_vin if packed_suffix.isdecimal() else ""):
        if re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
            identity["vin"] = vin
            break
    # The build date and the software number are candidates in the published evidence.
    stamp = vin_data[15:19].hex()
    if len(stamp) == 8 and stamp.isdecimal():
        try:
            identity["build_date"] = date(int(stamp[4:]), int(stamp[2:4]), int(stamp[:2])).isoformat()
        except ValueError:
            pass
    part_data = payload(part_frame, bytes((0x5A, 0x9A)))
    for key, data in (("software_number", vin_data[20:26]), ("part_number", part_data[:6])):
        # Three letters followed by six packed decimal digits, such as NNN000130.
        if len(data) == 6 and data[:3].isalpha() and data[3:].hex().isdecimal():
            identity[key] = data[:3].decode("ascii") + data[3:].hex()
    map_data = payload(map_frame, b"\x61\x32")
    if len(map_data) >= 20:
        for key, start, end in (("map_name", 0, 8), ("fuel_variant", 8, 16), ("homologation", 16, 20)):
            value = map_data[start:end].strip(b" \x00")
            if value and all(32 <= byte <= 126 for byte in value):
                identity[key] = value.decode("ascii")
    if not identity:
        raise ValueError("A ECU não devolveu VIN ou identificação do mapa num formato reconhecido.")
    return identity


def read_engine_identity(port, bitbang, uart, report):
    with usb_session(port, bitbang, uart, report, diagnostic=True):
        frames = []
        for request in (bytes.fromhex("02 1A 87 A3"), bytes.fromhex("02 21 32 55"),
                        bytes.fromhex("02 1A 9A B6")):
            sleep(0.055)
            try:
                frames.append(exchange(port, request, lambda _: None))
            except TimeoutError:
                frames.append(b"")
        vin_frame = frames[0]
        if len(vin_frame) == 5 and vin_frame[:3] == b"\x03\x7f\x1a" and sum(vin_frame[:-1]) & 255 == vin_frame[-1]:
            report(f"VIN: ECU recusou o pedido (0x{vin_frame[3]:02X})")
        elif vin_frame:
            report(f"VIN: resposta com {len(vin_frame)} bytes")
        else:
            report("VIN: sem resposta da ECU")
        identity = decode_engine_identity(*frames)
        if "vin" not in identity:
            report("VIN indisponível na resposta da centralina do motor")
        return identity


ENGINE_PIDS = (
    (0x0D, "speed", 1, 1),
    (0x1C, "map", 8, 10000),
    (0x09, "rpm", 2, 1),
    (0x10, "battery", 4, 1000),
    (0x23, "ambient_pressure", 4, 10000),
    (0x1B, "pedal", (8, 10), 1000),
    (0x01, "fuelling", 44, 1),
    (0x1E, "switches", 2, 1),
    (0x37, "egr_command", 2, 100),
    (0x38, "wastegate_command", 2, 100),
    (0x40, "cylinder_balance", 10, 1),
    (0x1D, "injection_detail", (16, 18), 1),
    (0x36, "relay_outputs", 2, 1),
    (0x21, "idle_error", 2, 1),
    (0x45, "egr_inlet", 2, 100),
)


def decode_engine_pid(reply, pid, name, size, scale):
    lengths = (size,) if isinstance(size, int) else size
    if (len(reply) - 4 not in lengths or reply[:3] != bytes((len(reply) - 2, 0x61, pid))
            or (sum(reply[:-1]) & 0xFF) != reply[-1]):
        return {}

    def word(index):
        offset = 3 + index * 2
        return int.from_bytes(reply[offset:offset + 2], "big")

    if name == "pedal":
        # Two layouts are published. The short one (8 bytes) has no track 3: track 1, track 2,
        # position, supply. Neither is checked on this car yet.
        if len(reply) - 4 == 8:
            return {"pedal_1": word(0) / 1000, "pedal_2": word(1) / 1000,
                    "throttle": word(2) / 100, "pedal_supply": word(3) / 1000}
        # In the long one the word at offset 6 is the pedal position in 0.01 %. pedal_4 still
        # reads it as volts until that is checked on the car.
        return {**{f"pedal_{label}": word(index) / 1000
                   for index, label in enumerate(("1", "2", "3", "4", "supply"))},
                "throttle": word(3) / 100}
    if name == "fuelling":
        return {
            "maf": word(13) / 10, "injection": word(17) / 100,
            "driver_demand": word(14) / 100, "maf_mass": word(15) / 10,
            "map_mass": word(16) / 10, "torque_limit": word(19) / 100,
            "smoke_limit": word(20) / 100, "idle_demand": word(21) / 100,
        }
    if name == "injection_detail":
        return {"driver_demand": int.from_bytes(reply[3:5], "big", signed=True) / 100,
                "injection": word(3) / 100, "smoke_limit": word(5) / 100,
                "torque_limit": word(6) / 100, "idle_demand": word(7) / 100}
    if name == "relay_outputs":
        first, second = reply[3:5]
        return {"ac_fan_drive": bool(first & 2), "main_relay": bool(second & 1),
                "fuel_pump_relay": bool(second & 4), "ac_clutch_drive": bool(second & 8),
                "mil_on": bool(second & 16), "glow_lamp": bool(second & 32),
                "glow_relay": bool(second & 64)}
    if name == "idle_error":
        return {"idle_error": int.from_bytes(reply[3:5], "big", signed=True)}
    if name == "cylinder_balance":
        return {f"cylinder_{i + 1}": int.from_bytes(reply[3 + i * 2:5 + i * 2], "big", signed=True)
                for i in range(5)}
    if name == "switches":
        first, second = reply[3:5]
        # The brake and cruise bits follow openostler/ostler-pack-lr-d2, which checked them on
        # another Discovery 2 on 2026-10-03 and 2026-10-04. The rest is unconfirmed.
        return {
            "brake_secondary": bool(first & 1),
            "clutch": not bool(first & 2),
            "cruise_main": bool(first & 4),
            "cruise_set": bool(first & 8),
            "cruise_resume": bool(first & 16),
            "ac_fan_request": not bool(second & 4),
            "ac_clutch_request": not bool(second & 8),
            "transfer_low": bool(second & 64),
            "brake_primary": not bool(second & 128),
        }
    if name == "map":
        return {"map": word(0) / 10000, "map_direct": word(1) / 10000,
                "maf_sensor_v": word(3) / 1000}
    if name == "ambient_pressure":
        return {"ambient_pressure": word(0) / 10000, "ambient_direct": word(1) / 10000}
    if name == "battery":
        return {"battery": word(0) / 1000, "battery_direct": word(1) / 1000}
    raw = reply[3] if size == 1 else word(0)
    return {name: raw if scale == 1 else raw / scale}


def read_temperatures(port, report, stop):
    """Read the temperature block, asking once more if the reply is lost or damaged.

    A second failure is raised: the ECU ends the session after about 5 s of silence, so the
    caller has to open a new one. Returns None if a stop was requested.
    """
    from td5 import decode_coolant

    for last_attempt in (False, True):
        try:
            frame = request_temperature(port, report)
            sample = {"coolant": decode_coolant(frame)}
            break
        except (TimeoutError, ValueError) as error:
            if last_attempt:
                raise
            report(f"Temperatura: {error} · a repetir o pedido")
            port.purge_buffers()
            if stop.wait(0.055):
                return None
    for name, offset in (("inlet_temp", 7), ("fuel_temp", 15)):
        sample[name] = (int.from_bytes(frame[offset:offset + 2], "big") - 2732) / 10
    return sample


def request_engine_pid(port, pid, report):
    """Ask for one block. A damaged reply, or a late one to another request, raises ValueError."""
    reply = exchange(port, bytes((2, 0x21, pid, (0x23 + pid) & 0xFF)), report)
    refused = reply[1:3] == b"\x7f\x21"
    if (sum(reply[:-1]) & 0xFF) != reply[-1] or not (refused or reply[1:3] == bytes((0x61, pid))):
        raise ValueError(f"resposta danificada · {reply.hex(' ').upper()}")
    return reply


def engine_readings(port, bitbang, uart, report, *, stop, publish):
    optional = {}
    next_attempt = {}
    misses = {}
    cycle = 0
    with usb_session(port, bitbang, uart, report, diagnostic=True):
        if stop.is_set():
            return
        while not stop.wait(0.055):
            sample = read_temperatures(port, report, stop)
            if sample is None:
                return
            primary = ENGINE_PIDS[:4]
            secondary = ENGINE_PIDS[4:]
            # Cache the last supported response for the less frequently sampled groups.
            for pid, name, payload_size, scale in (*primary, secondary[cycle % len(secondary)]):
                if monotonic() < next_attempt.get(pid, 0):
                    continue
                if stop.wait(0.055):
                    return
                try:
                    reply = request_engine_pid(port, pid, report)
                except (TimeoutError, ValueError) as error:
                    report(f"PID {pid:02X}: " + ("sem resposta" if isinstance(error, TimeoutError) else str(error)))
                    port.purge_buffers()
                    optional.pop(pid, None)
                    # One lost reply is asked again in the next cycle. A second one in a row
                    # pauses this block, because each unanswered request costs 2 s.
                    misses[pid] = misses.get(pid, 0) + 1
                    if misses[pid] >= 2:
                        misses[pid] = 0
                        next_attempt[pid] = monotonic() + 15
                    # Refresh coolant between optional requests that time out.
                    break
                misses[pid] = 0
                decoded = decode_engine_pid(reply, pid, name, payload_size, scale)
                if decoded:
                    optional[pid] = decoded
                else:
                    next_attempt[pid] = monotonic() + 15
                    optional.pop(pid, None)
                    report(f"PID {pid:02X}: resposta não reconhecida · {reply.hex(' ').upper()}")
            for values in optional.values():
                sample.update(values)
            if "map" in sample and sample.get("ambient_pressure", 0) > 0:
                sample["boost"] = round(sample["map"] - sample["ambient_pressure"], 4)
            publish(sample)
            cycle += 1
            if stop.wait(1):
                return


def scan_usb() -> None:
    from pyftdi.ftdi import Ftdi

    Ftdi.show_devices("ftdi://ftdi:232/?")


def listen_kline(port, *, baud, duration, report):
    """Log received UART bytes via an electrically receive-only interface."""
    port.set_baudrate(baud)
    port.set_line_property(8, 1, "N")
    port.purge_buffers()
    start = monotonic()
    while monotonic() - start < duration:
        data = port.read_data_bytes(256, attempt=1)
        if data:
            report(f"{monotonic() - start:.3f} RX {data.hex(' ').upper()}")
        else:
            sleep(0.002)


def run_usb_probe(url: str, *, report=None) -> bytes:
    return run_usb_operation(url, probe_usb, report=report)


def run_usb_operation(url, operation, *, report=None):
    from pyftdi.ftdi import Ftdi
    from pyftdi.usbtools import UsbTools, UsbToolsError

    if report is None:
        report = lambda line: print(line, flush=True)

    # The OS can assign a different USB device address after reconnection.
    UsbTools.flush_cache()
    port = Ftdi()
    try:
        port.open_from_url(url)
    except UsbToolsError as error:
        raise OSError(f"Interface USB indisponível · {error}") from error
    try:
        return operation(port, Ftdi.BitMode.BITBANG, Ftdi.BitMode.RESET, report)
    finally:
        port.close()
