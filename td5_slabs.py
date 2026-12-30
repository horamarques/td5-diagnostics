"""Read-only WABCO SLABS (ABS and SLS) session through an FT232RL USB KKL cable.

Protocol facts (address, frames, identifiers, timing) follow the evidence
published in openostler/ostler-pack-lr-d2, references/slabs (data CC BY-SA 4.0).
This module never clears faults. Every transmitted frame must be in ALLOWED,
except the SLS compressor, raise and lower routines, which are sent only on request.
"""
import argparse
import json
import re
from datetime import datetime, timezone
from time import monotonic, perf_counter, sleep as real_sleep

from td5_sls import sensor_supply_status

START = bytes.fromhex("81 29 F7 81 22")
IDENTIFY = bytes.fromhex("02 1A 8A A6")
SOFTWARE = bytes.fromhex("02 1A 8B A7")
VIN = bytes.fromhex("02 1A 8D A9")
STOP = bytes.fromhex("01 82 83")

LOGGED_FAULTS, CURRENT_FAULTS = 0x11, 0x47
SUPPLY, HEIGHTS, COMPRESSOR, DOORS = 0x53, 0x54, 0x55, 0x56
# 0x44 carries the voltages the module sees. 0x49 and 0x57 are engine data candidates.
ENGINE_LIDS = (0x44, 0x49, 0x57)
# Blocks the reference tool reads on its settings screen. Their meaning is not public.
SETTINGS_LIDS = (0x45, 0x46, 0x49, 0x59)
# Gear and transfer switches, wheel speeds, brake input and wheel sensor voltages.
SWITCHES, WHEEL_SPEEDS, BRAKE, WHEEL_SENSORS = 0x42, 0x43, 0x48, 0x50
READ_LIDS = (LOGGED_FAULTS, CURRENT_FAULTS, SUPPLY, HEIGHTS, COMPRESSOR, DOORS, *ENGINE_LIDS,
             *SETTINGS_LIDS, SWITCHES, WHEEL_SPEEDS, BRAKE, WHEEL_SENSORS)


def read_request(lid: int) -> bytes:
    frame = bytes((2, 0x21, lid))
    return frame + bytes((sum(frame) & 0xFF,))


ALLOWED = frozenset({START, IDENTIFY, SOFTWARE, VIN, STOP, *map(read_request, READ_LIDS)})
# Active command. The reference tool sends this frame for its SLS compressor test.
COMPRESSOR_TEST = bytes.fromhex("03 31 30 28 8C")
# Active commands. The reference tool sends these frames to raise one side.
RAISE_LEFT = bytes.fromhex("03 31 33 28 8F")
RAISE_RIGHT = bytes.fromhex("03 31 34 28 90")
# Active commands published for lowering one side. Not yet tried on this car.
LOWER_LEFT = bytes.fromhex("03 31 35 28 91")
LOWER_RIGHT = bytes.fromhex("03 31 36 28 92")
RAISE_CEILING = 150  # Counts. Published cars sit at about 135 to 165 when level.

# Bits confirmed by the published capture. The others have no public text yet.
FAULT_TEXT = {
    (3, 4): "sensor de velocidade da roda dianteira direita · sinal demasiado baixo",
    (10, 4): "interruptor da válvula shuttle · falha elétrica",
}
SUPPLY_SCALE = 0.024  # Candidate: 0xD1 was shown as about 5 V by the reference tool.


def split_frames(data: bytes) -> list[bytes]:
    """Return the checksum-valid length-prefixed frames found in a settled burst."""
    frames, index = [], 0
    while index < len(data):
        end = index + data[index] + 2
        if (1 <= data[index] <= 63 and end <= len(data)
                and sum(data[index:end - 1]) & 0xFF == data[end - 1]):
            frames.append(bytes(data[index:end]))
            index = end
        else:
            index += 1
    return frames


def decode_faults(block: bytes) -> list[dict]:
    if len(block) < 16:
        raise ValueError(f"Bloco de falhas SLABS incompleto · {block.hex(' ').upper()}")
    return [{"byte": index, "bit": bit, "text": FAULT_TEXT.get((index, bit), "não identificada")}
            for index, value in enumerate(block[:16])
            for bit in range(8) if value & (1 << bit)]


def decode_supply(data: bytes) -> dict:
    if len(data) < 2:
        raise ValueError(f"Resposta de alimentação SLS incompleta · {data.hex(' ').upper()}")
    volts = [round(value * SUPPLY_SCALE, 2) for value in data[:2]]
    return {"raw": data.hex(" ").upper(), "scale": "candidata",
            "left_v": volts[0], "right_v": volts[1],
            "left_status": sensor_supply_status(volts[0]),
            "right_status": sensor_supply_status(volts[1])}


def decode_heights(data: bytes) -> dict:
    if len(data) < 2:
        raise ValueError(f"Resposta de alturas SLS incompleta · {data.hex(' ').upper()}")
    return {"left": data[0], "right": data[1]}


def decode_doors(data: bytes) -> dict:
    # Byte 0 bit 0 is the any-door input in the published evidence. Other bits are unknown.
    if not data:
        raise ValueError("Resposta de portas SLABS vazia")
    return {"raw": data.hex(" ").upper(), "open": bool(data[0] & 1)}


def decode_voltages(data: bytes) -> dict:
    """Battery and module supply from bytes 12 and 13 of the 0x44 block, 1/16 V each."""
    if len(data) < 14:
        raise ValueError(f"Bloco de tensões SLABS incompleto · {data.hex(' ').upper()}")
    return {"battery_v": round(data[12] / 16, 2), "supply_v": round(data[13] / 16, 2)}


def decode_abs_inputs(switches, speeds, brake, sensors) -> dict:
    """Decode the ABS input blocks that answered. A missing or short block is left out.

    The wheel order (front left, front right, rear left, rear right), the wheel speed
    unit and the 0.02 V sensor scale are not confirmed in the published evidence.
    """
    inputs = {}
    if switches:
        inputs["switches"] = {
            "raw": switches.hex(" ").upper(), "neutral": bool(switches[0] & 0x01),
            "transfer_low": bool(switches[0] & 0x04), "reverse": bool(switches[0] & 0x08),
            "diff_lock": bool(switches[0] & 0x10)}
    if speeds is not None and len(speeds) >= 8:
        inputs["wheel_speeds_raw"] = [int.from_bytes(speeds[index:index + 2], "little")
                                      for index in range(0, 8, 2)]
    if brake is not None and len(brake) >= 2:
        inputs["brake_raw"] = int.from_bytes(brake[:2], "big")
    if sensors is not None and len(sensors) >= 4:
        inputs["wheel_sensor_v"] = [round(value * 0.02, 2) for value in sensors[:4]]
    return inputs


def decode_text(data: bytes) -> str | None:
    text = data.rstrip(bytes((0x00, 0xFF, 0x20)))  # Padding seen in identification blocks.
    return text.decode("ascii") if text and all(32 <= byte <= 126 for byte in text) else None


def wait_until(target: float) -> None:
    while perf_counter() < target:
        pass


def fast_init(port, bitbang, uart, sleep) -> None:
    """Send a 25 ms low and 25 ms high wake-up pattern and return when it ends."""
    port.set_bitmode(0x01, bitbang)
    try:
        # Entering bit-bang can pull the line low briefly. Idle longer than W5.
        port.write_data(b"\x01")
        sleep(0.35)
        port.write_data(b"\x00")
        low = perf_counter()
        wait_until(low + 0.025)
        port.write_data(b"\x01")
        high = perf_counter()
    finally:
        port.set_bitmode(0x00, uart)
    port.set_baudrate(10400)
    port.set_line_property(8, 1, "N")
    port.purge_buffers()
    wait_until(high + 0.025)


def exchange(port, request: bytes, report, *, sleep, timeout=1.0, gap=0.05,
             allowed=ALLOWED, clock=monotonic, idle=real_sleep) -> list[bytes]:
    """Send one allowed frame and return the valid frames received after its echo."""
    if request not in allowed:
        raise ValueError(f"Trama SLABS não permitida · {request.hex(' ').upper()}")
    report(f"TX {request.hex(' ').upper()}")
    for index, value in enumerate(request):
        if index:
            sleep(0.005)
        port.write_data(bytes((value,)))
    data = bytearray()
    deadline = clock() + timeout
    last = None
    while clock() < deadline:
        chunk = port.read_data_bytes(64, attempt=1)
        if chunk:
            data.extend(chunk)
            last = clock()
        elif last is not None and clock() - last >= gap and len(data) > len(request):
            break
        else:
            idle(0.002)
    reply = bytes(data[len(request):] if data.startswith(request) else data)
    report(f"RX {reply.hex(' ').upper() or 'sem resposta'}")
    return split_frames(reply)


def positive(frames: list[bytes], service: int, option: int, report) -> bytes | None:
    """Return the data field of a positive reply, or None after reporting why not."""
    for frame in frames:
        if frame[1] == service + 0x40 and frame[2:3] == bytes((option,)):
            return frame[3:-1]
        if frame[1] == 0x7F and frame[2:3] == bytes((service,)) and len(frame) >= 5:
            report(f"Pedido {service:02X} {option:02X} recusado (0x{frame[3]:02X})")
            return None
    report(f"Pedido {service:02X} {option:02X} sem resposta válida")
    return None


def open_session(port, bitbang, uart, log, *, quiet, attempts, retry=28.0, sleep=real_sleep,
                 **timing) -> bytes:
    """Wake the SLABS and return its keywords, or raise RuntimeError when it stays silent."""
    for attempt in range(1, attempts + 1):
        pause = quiet if attempt == 1 else retry
        log(f"Silêncio no barramento · {pause:g} s · tentativa {attempt}/{attempts}")
        sleep(pause)
        fast_init(port, bitbang, uart, sleep)
        frames = exchange(port, START, log, sleep=sleep, timeout=0.6, gap=0.12,
                          **timing)
        if any(frame[:3] == b"\x03\x7F\x81" for frame in frames):
            log("Outra centralina recusou o StartCommunication · sessão do motor ainda aberta")
        accepted = [frame for frame in frames if frame[:2] == b"\x03\xC1"]
        if accepted:
            keywords = accepted[0][2:4]
            log(f"SLABS StartCommunication aceite · keywords {keywords.hex(' ').upper()}")
            return keywords
    raise RuntimeError("A SLABS não respondeu ao StartCommunication. Desliga a ignição "
                       "durante 10 segundos, volta à posição II e repete.")


def close_session(port, log, *, sleep=real_sleep, **timing) -> None:
    sleep(0.055)
    try:
        if b"\x01\xC2\xC3" not in exchange(port, STOP, log, sleep=sleep, **timing):
            log("A SLABS não confirmou o StopCommunication")
    except OSError as error:
        log(f"StopCommunication falhou · {error}")


def read_slabs(port, bitbang, uart, report, *, quiet=30.0, attempts=3, retry=28.0,
               samples=3, door_samples=1, raise_pulses=0, raise_read_every=1, watch=0,
               engine_samples=0, settings=False, abs_inputs=False, identity=False,
               compressor_test=False, sleep=real_sleep) -> dict:
    """Open a SLABS session, read identification, faults and SLS inputs, and close it.

    With raise_pulses, send that many raise routines per side, alternating left and
    right, and stop when one is not accepted, a height reading fails or a side reaches
    RAISE_CEILING. The heights are read after every raise_read_every routines. Above 1,
    the routines follow each other with almost no pause.
    Each watch cycle reads the current faults, the heights and the doors again.
    Each engine sample reads the voltage block and the two engine data candidates.
    With settings, read the raw settings blocks once.
    With abs_inputs, read the gear switches, wheel speeds, brake input and wheel sensors.
    With identity, read the software versions and the VIN stored in the module.
    With compressor_test, also start the SLS compressor routine once and record the
    compressor and height readings that follow it.
    """
    started = monotonic()
    transcript = []

    def log(line: str) -> None:
        line = f"{monotonic() - started:8.3f} {line}"
        transcript.append(line)
        report(line)

    keywords = open_session(port, bitbang, uart, log, quiet=quiet, attempts=attempts,
                            retry=retry, sleep=sleep)
    result = {"keywords": keywords.hex(" ").upper(), "identification": None,
              "logged_faults": None, "current_faults": None, "supply": None,
              "heights": [], "compressor_raw": None, "doors": [], "watch": [], "engine": [],
              "frames": transcript}

    def read(lid: int) -> bytes | None:
        sleep(1.0)  # The module tolerates about one frame per second.
        return positive(exchange(port, read_request(lid), log, sleep=sleep), 0x21, lid, log)

    try:
        sleep(0.15)
        block = positive(exchange(port, IDENTIFY, log, sleep=sleep), 0x1A, 0x8A, log)
        if block is None:
            log("Sessão SLABS por confirmar · sem resposta à identificação")
        else:
            result["identification"] = block.hex(" ").upper()
        for key, lid in (("logged_faults", LOGGED_FAULTS), ("current_faults", CURRENT_FAULTS)):
            data = read(lid)
            if data is not None:
                result[key] = {"raw": data[:16].hex(" ").upper(), "faults": decode_faults(data)}
        data = read(SUPPLY)
        if data is not None:
            result["supply"] = decode_supply(data)
        for _ in range(samples):
            data = read(HEIGHTS)
            if data is not None:
                result["heights"].append({"raw": data.hex(" ").upper(), **decode_heights(data)})
        data = read(COMPRESSOR)
        if data is not None:
            result["compressor_raw"] = data.hex(" ").upper()
        for _ in range(door_samples):
            data = read(DOORS)
            if data is not None:
                result["doors"].append({"time": round(monotonic() - started, 1),
                                        **decode_doors(data)})
        if raise_pulses:
            result["raise"] = []
            log("Subida comandada SLS · comando ativo")
        for index in range(raise_pulses * 2):
            side, request = (("left", RAISE_LEFT), ("right", RAISE_RIGHT))[index % 2]
            chained = raise_read_every > 1
            sleep(0.95 if chained else 1.0)
            frames = exchange(port, request, log, sleep=sleep, timeout=2.0,
                              gap=0.1 if chained else 0.4,
                              allowed=ALLOWED | {RAISE_LEFT, RAISE_RIGHT})
            accepted = positive(frames, 0x31, request[2], log) is not None
            pulse = {"time": round(monotonic() - started, 1), "side": side, "accepted": accepted}
            result["raise"].append(pulse)
            if accepted and (index + 1) % raise_read_every and index + 1 < raise_pulses * 2:
                continue
            heights = read(HEIGHTS)
            pulse["heights_raw"] = None if heights is None else heights.hex(" ").upper()
            if not accepted or heights is None or max(heights[:2]) >= RAISE_CEILING:
                break
        for _ in range(watch):
            faults, heights, doors = read(CURRENT_FAULTS), read(HEIGHTS), read(DOORS)
            result["watch"].append({
                "time": round(monotonic() - started, 1),
                "current_raw": None if faults is None else faults[:16].hex(" ").upper(),
                "heights_raw": None if heights is None else heights.hex(" ").upper(),
                "doors_raw": None if doors is None else doors.hex(" ").upper()})
        for _ in range(engine_samples):
            sample = {"time": round(monotonic() - started, 1)}
            for lid in ENGINE_LIDS:
                data = read(lid)
                sample[f"{lid:02X}"] = None if data is None else data.hex(" ").upper()
                if lid == 0x44 and data is not None:
                    sample.update(decode_voltages(data))
            result["engine"].append(sample)
        if settings:
            result["settings"] = {}
            for lid in SETTINGS_LIDS:
                data = read(lid)
                result["settings"][f"{lid:02X}"] = None if data is None else data.hex(" ").upper()
        if abs_inputs:
            result["abs"] = decode_abs_inputs(read(SWITCHES), read(WHEEL_SPEEDS), read(BRAKE),
                                               read(WHEEL_SENSORS))
        if identity:
            for key, request in (("software", SOFTWARE), ("vin", VIN)):
                sleep(1.0)
                frames = exchange(port, request, log, sleep=sleep)
                data = positive(frames, 0x1A, request[2], log)
                result[key] = None if data is None else decode_text(data)
            if result["software"] is not None:
                result["software"] = result["software"].split()
            if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", result["vin"] or ""):
                result["vin"] = None
        if compressor_test:
            result["compressor_test"] = test = {"reply": None, "samples": []}
            sleep(1.0)
            log("Teste do compressor SLS · comando ativo")
            frames = exchange(port, COMPRESSOR_TEST, log, sleep=sleep, timeout=2.0, gap=0.4,
                              allowed=ALLOWED | {COMPRESSOR_TEST})
            reply = positive(frames, 0x31, 0x30, log)
            if reply is not None:
                test["reply"] = reply.hex(" ").upper()
                for _ in range(8):
                    relay, heights = read(COMPRESSOR), read(HEIGHTS)
                    test["samples"].append({
                        "time": round(monotonic() - started, 1),
                        "compressor_raw": None if relay is None else relay.hex(" ").upper(),
                        "heights_raw": None if heights is None else heights.hex(" ").upper()})
    finally:
        close_session(port, log, sleep=sleep)
    return result


def summary(result: dict) -> list[str]:
    lines = [f"SLABS · keywords {result['keywords']}"]
    for key, label in (("logged_faults", "Falhas registadas"), ("current_faults", "Falhas atuais")):
        block = result[key]
        if block is None:
            lines.append(f"{label}: sem leitura")
            continue
        lines.append(f"{label}: {len(block['faults'])} · {block['raw']}")
        lines.extend(f"  byte {fault['byte']}, bit {fault['bit']} · {fault['text']}"
                     for fault in block["faults"])
    supply = result["supply"]
    if supply:
        lines.append(f"Alimentação dos sensores (escala candidata): esquerdo {supply['left_v']:g} V "
                     f"· {supply['left_status']}, direito {supply['right_v']:g} V "
                     f"· {supply['right_status']}")
    for sample in result["heights"]:
        lines.append(f"Altura (contagens): esquerda {sample['left']}, direita {sample['right']}")
    if result["compressor_raw"]:
        lines.append(f"Relé do compressor (bruto): {result['compressor_raw']}")
    previous = None
    for sample in result["doors"]:
        if sample["open"] != previous:
            state = "porta aberta" if sample["open"] else "portas fechadas"
            lines.append(f"Portas aos {sample['time']:g} s: {state} · {sample['raw']}")
        previous = sample["open"]
    for pulse in result.get("raise", []):
        if "heights_raw" not in pulse:
            continue
        side = "esquerda" if pulse["side"] == "left" else "direita"
        state = "aceite" if pulse["accepted"] else "sem confirmação"
        lines.append(f"Subida aos {pulse['time']:g} s: {side} · {state} "
                     f"· alturas {pulse['heights_raw']}")
    previous = None
    for sample in result["watch"]:
        state = (sample["current_raw"], sample["heights_raw"], sample["doors_raw"])
        if state != previous:
            lines.append(f"Vigia aos {sample['time']:g} s: falhas atuais {state[0]} "
                         f"· alturas {state[1]} · portas {state[2]}")
        previous = state
    for sample in result["engine"]:
        volts = (f"bateria {sample['battery_v']:g} V · alimentação {sample['supply_v']:g} V"
                 if "battery_v" in sample else "tensões sem leitura")
        lines.append(f"Motor aos {sample['time']:g} s: {volts} · 49: {sample['49']} "
                     f"· 57: {sample['57']}")
    for lid, raw in result.get("settings", {}).items():
        lines.append(f"Definições (bruto) {lid}: {raw}")
    inputs = result.get("abs", {})
    if "switches" in inputs:
        active = [label for key, label in (("neutral", "neutro"), ("reverse", "marcha-atrás"),
                                           ("transfer_low", "reduzidas"),
                                           ("diff_lock", "bloqueio do diferencial"))
                  if inputs["switches"][key]]
        lines.append(f"Interruptores: {', '.join(active) or 'nenhum ativo'} "
                     f"· {inputs['switches']['raw']}")
    for key, label in (("wheel_speeds_raw", "Velocidade das rodas (bruto)"),
                       ("wheel_sensor_v", "Sensores das rodas (V, escala candidata)"),
                       ("brake_raw", "Travão (bruto)")):
        if key in inputs:
            lines.append(f"{label}: {inputs[key]}")
    if result.get("software"):
        lines.append(f"Software do SLABS: {' '.join(result['software'])}")
    if result.get("vin"):
        lines.append(f"VIN no SLABS: {result['vin']}")
    test = result.get("compressor_test")
    if test:
        state = "sem confirmação" if test["reply"] is None else f"aceite · {test['reply']}"
        lines.append(f"Teste do compressor: {state}")
        lines.extend(f"  {sample['time']:g} s · relé {sample['compressor_raw']} "
                     f"· alturas {sample['heights_raw']}" for sample in test["samples"])
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", default="ftdi://ftdi:232/1", help="FTDI URL")
    parser.add_argument("--quiet", type=float, default=30.0,
                        help="Seconds of bus silence before the first attempt")
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--samples", type=int, default=3, help="Height readings")
    parser.add_argument("--door-samples", type=int, default=1, help="Door readings")
    parser.add_argument("--raise-pulses", type=int, default=0,
                        help="Raise routines per side (active command)")
    parser.add_argument("--raise-read-every", type=int, default=1,
                        help="Read the heights after this many raise routines")
    parser.add_argument("--watch", type=int, default=0,
                        help="Extra cycles of current faults, heights and doors")
    parser.add_argument("--engine-samples", type=int, default=0,
                        help="Readings of the voltage block and engine data candidates")
    parser.add_argument("--settings", action="store_true", help="Read the raw settings blocks")
    parser.add_argument("--abs-inputs", action="store_true",
                        help="Read gear switches, wheel speeds, brake input and wheel sensors")
    parser.add_argument("--identity", action="store_true",
                        help="Read the software versions and the VIN stored in the module")
    parser.add_argument("--compressor-test", action="store_true",
                        help="Start the SLS compressor routine once (active command)")
    parser.add_argument("--out", help="JSON file for the result")
    args = parser.parse_args()
    if (not 0 <= args.quiet <= 120 or not 1 <= args.attempts <= 5
            or not 1 <= args.samples <= 30 or not 1 <= args.door_samples <= 120
            or not 0 <= args.watch <= 60 or not 0 <= args.engine_samples <= 30
            or not 0 <= args.raise_pulses <= 60 or not 1 <= args.raise_read_every <= 10):
        parser.error("Specify 0–120 s of silence, 1–5 attempts, 1–30 samples, "
                     "1–120 door samples, 0–60 watch cycles, 0–30 engine samples, "
                     "0–60 raise pulses and a height reading every 1–10 pulses")
    from td5_usb import run_usb_operation

    now = datetime.now(timezone.utc)
    try:
        result = run_usb_operation(args.url, lambda port, bitbang, uart, report: read_slabs(
            port, bitbang, uart, report, quiet=args.quiet, attempts=args.attempts,
            samples=args.samples, door_samples=args.door_samples,
            raise_pulses=args.raise_pulses, raise_read_every=args.raise_read_every,
            watch=args.watch,
            engine_samples=args.engine_samples, settings=args.settings,
            abs_inputs=args.abs_inputs, identity=args.identity,
            compressor_test=args.compressor_test))
    except ImportError as error:
        parser.exit(1, f"USB dependency unavailable: {error}. Install requirements-usb.txt.\n")
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Leitura SLABS falhou: {error}\n")
    path = args.out or f"td5-slabs-{now:%Y%m%d-%H%M%S}.json"
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"timestamp": now.isoformat(), "source": args.url, **result},
                  handle, ensure_ascii=False, indent=2)
    print("\n".join(summary(result)))
    print(f"Resultado guardado em {path}")


if __name__ == "__main__":
    main()
