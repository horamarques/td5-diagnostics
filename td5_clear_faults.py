"""Erase the engine fault memory of the Td5 ECU over the USB K-line cable.

This is the only command in the project that changes something in the ECU. The dashboard
never calls it. Run it with the ignition on and the engine stopped:

    python3 td5_clear_faults.py --yes
"""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from td5_usb import clear_engine_faults, decode_engine_faults, run_usb_operation


def main():
    parser = argparse.ArgumentParser(description="Erase the Td5 engine fault memory.")
    parser.add_argument("--url", default="ftdi://ftdi:232:12345678/1")
    parser.add_argument("--yes", action="store_true", help="confirm that the fault memory may be erased")
    args = parser.parse_args()
    if not args.yes:
        parser.error("add --yes to erase the engine fault memory")
    before, after = run_usb_operation(args.url, clear_engine_faults)
    now = datetime.now(timezone.utc)
    record = {"time": now.isoformat(timespec="seconds"), "module": "Lucas Td5", "action": "clear_engine_faults"}
    for name, frame in (("before", before), ("after", after)):
        record[name] = {"codes": decode_engine_faults(frame), "frame": frame.hex(" ").upper()}
    out = Path(__file__).with_name(f"td5-falhas-limpeza-{now:%Y%m%d-%H%M%S}.json")
    out.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Antes ·", " ".join(record["before"]["codes"]) or "sem códigos")
    print("Depois ·", " ".join(record["after"]["codes"]) or "sem códigos")
    print("Registo ·", out.name)


if __name__ == "__main__":
    main()
