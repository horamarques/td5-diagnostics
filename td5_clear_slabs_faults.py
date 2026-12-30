"""Erase the fault memory of the SLABS (ABS and rear suspension) over the USB K-line cable.

Run it with the car parked and the ignition on. The dashboard never calls it.

    python3 td5_clear_slabs_faults.py --simulate
    python3 td5_clear_slabs_faults.py --yes

It reads the faults, erases them, reads them again and saves both readings. A fault that is
still present comes back. The request `14 FF FF` and its reply `54` were published from
another Discovery 2. They have not been tried on this car.
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, sleep as real_sleep

from td5_height import read_block, wheel_problem
from td5_slabs import (ALLOWED, CURRENT_FAULTS, LOGGED_FAULTS, close_session, decode_faults, exchange,
                       open_session)
from td5_usb import run_usb_operation

CLEAR_FAULTS = bytes.fromhex("03 14 FF FF 15")
CLEARED = bytes.fromhex("01 54 55")

OUTCOMES = {
    "cleared": "O SLABS confirmou a limpeza das falhas.",
    "nothing": "Não há falhas registadas. Nada foi apagado.",
    "no_reading": "O SLABS não respondeu a uma leitura necessária. Nada foi apagado.",
    "vehicle_moving": "As rodas não aparecem paradas na leitura do SLABS. Nada foi apagado.",
    "not_confirmed": "O SLABS não confirmou a limpeza. Compara as duas leituras.",
}


def clear_slabs_faults(port, bitbang, uart, report, *, quiet=30.0, attempts=3, sleep=real_sleep,
                       clock=monotonic, idle=real_sleep) -> dict:
    timing = {"sleep": sleep, "clock": clock, "idle": idle}
    transcript = []

    def log(line: str) -> None:
        transcript.append(line)
        report(line)

    def read_faults() -> dict | None:
        blocks = {}
        for name, lid in (("logged", LOGGED_FAULTS), ("current", CURRENT_FAULTS)):
            data = read_block(port, lid, log, **timing)
            if data is None or len(data) < 16:
                return None
            blocks[name] = {"raw": data[:16].hex(" ").upper(), "faults": decode_faults(data)}
        return blocks

    result = {"outcome": None, "before": None, "after": None, "frames": transcript}
    open_session(port, bitbang, uart, log, quiet=quiet, attempts=attempts, **timing)
    try:
        result["before"] = read_faults()
        problem = "no_reading" if result["before"] is None else wheel_problem(port, log, **timing)
        if problem is None and not result["before"]["logged"]["faults"]:
            problem = "nothing"
        if problem:
            result["outcome"] = problem
            return result
        sleep(1.0)
        result["outcome"] = "not_confirmed"
        try:
            # The module writes its memory first and answers about 0.3 s later.
            frames = exchange(port, CLEAR_FAULTS, log, timeout=2.5, gap=0.5,
                              allowed=ALLOWED | {CLEAR_FAULTS}, **timing)
            if CLEARED in frames:
                result["outcome"] = "cleared"
            result["after"] = read_faults()
        except OSError as error:   # keep the first reading, which can no longer be repeated
            log(f"Ligação perdida · {error}")
        return result
    finally:
        close_session(port, log, **timing)


def describe(title: str, blocks: dict | None) -> list[str]:
    if blocks is None:
        return [f"{title} · sem leitura"]
    lines = []
    for name, label in (("logged", "registadas"), ("current", "atuais")):
        faults = blocks[name]["faults"]
        lines.append(f"{title} · {len(faults)} {label}")
        lines.extend(f"  byte {fault['byte']}, bit {fault['bit']} · {fault['text']}" for fault in faults)
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Erase the SLABS fault memory.")
    parser.add_argument("--url", default="ftdi://ftdi:232/1", help="FTDI URL")
    parser.add_argument("--yes", action="store_true", help="confirm that the fault memory may be erased")
    parser.add_argument("--simulate", action="store_true", help="use a simulated car, without the cable")
    args = parser.parse_args(argv)
    if args.simulate:
        from td5_slabs_sim import SimulatedCar

        car = SimulatedCar(logged={(14, 0), (14, 1), (15, 4), (15, 7)})
        result = clear_slabs_faults(car, "bitbang", "uart", lambda line: None, sleep=car.sleep,
                                    clock=car.clock, idle=car.sleep)
        print("Simulação · nenhum pedido foi enviado ao carro")
    elif not args.yes:
        parser.error("add --yes to erase the SLABS fault memory, or --simulate to try it without the car")
    else:
        try:
            result = run_usb_operation(args.url, clear_slabs_faults)
        except ImportError as error:
            parser.exit(1, f"USB dependency unavailable: {error}. Install requirements-usb.txt.\n")
        except (OSError, RuntimeError, ValueError) as error:
            parser.exit(1, f"Limpeza das falhas do SLABS interrompida: {error}\n")
        now = datetime.now(timezone.utc)
        out = Path(f"td5-falhas-slabs-limpeza-{now:%Y%m%d-%H%M%S}.json")
        out.write_text(json.dumps({"time": now.isoformat(timespec="seconds"), "module": "WABCO SLABS",
                                   "action": "clear_faults", **result}, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        print(f"Registo · {out}")
    print("\n".join([*describe("Antes", result["before"]), *describe("Depois", result["after"]),
                     OUTCOMES[result["outcome"]]]))
    return 0 if result["outcome"] in ("cleared", "nothing") else 1


if __name__ == "__main__":
    raise SystemExit(main())
