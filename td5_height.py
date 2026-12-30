"""Live rear height, millimetre calibration and set-height for the Discovery II SLS.

    python3 td5_height.py live
    python3 td5_height.py calibrate --left-mm 470 --right-mm 475
    python3 td5_height.py set --mm 480 --simulate normal
    python3 td5_height.py set --mm 480 --yes

`live` and `calibrate` only read. `set` moves the car: it needs --yes, and the dashboard
never calls it. It has only run in simulation. Heights are measured from the centre of
each rear wheel to the lower edge of the wheel arch, on level ground.
"""
import argparse
import json
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile
from threading import Event
from time import monotonic, sleep as real_sleep

from td5_slabs import (ALLOWED, DOORS, HEIGHTS, LOWER_LEFT, LOWER_RIGHT, RAISE_LEFT, RAISE_RIGHT,
                       WHEEL_SPEEDS, close_session, decode_doors, decode_heights, exchange,
                       open_session, positive, read_request)
from td5_usb import run_usb_operation

SIDES = ("left", "right")
SIDE_TEXT = {"left": "esquerda", "right": "direita"}
CALIBRATION_FILE = "td5-altura-calibracao.json"

MM_PER_COUNT = 1.4  # Published approximation, used until two measurements give the real scale.
SCALE_LIMITS = (0.7, 2.8)  # Outside this the sensor is not following the car.
SCALE_SPAN = 10  # Counts between measurements needed to work out a scale.
MAX_POINTS = 10

# Published cars read about 135 to 165 when level. The limits below are choices of this project.
PLAUSIBLE = (40, 220)
TARGET_LIMITS = (110, 165)
CLOSE_ENOUGH = 1  # Stop commanding a side this many counts from the target.
TOLERANCE = 3  # Accepted error after settling, about 4 mm.
OVERSHOOT = 10
RAISE_BURST = 4  # Raise pulses between readings while far from the target.
NEAR = 6  # Counts from the target where raising goes one pulse at a time.
# Pulses on one side without PROGRESS counts of movement before giving up. The leaking car
# rose about 2 cm in 2 minutes, close to 0.25 counts per pulse.
RAISE_STALL, LOWER_STALL = 16, 5
PROGRESS = 3
SETTLE_SECONDS = 5
TIME_LIMIT, MAX_TIME_LIMIT = 180, 600
# All four wheels read 124 at rest on the published cars.
WHEEL_AT_REST, WHEEL_TOLERANCE = 124, 4
MAX_MISSED = 5
CALIBRATION_AGE = 30

COMMANDS = {("left", 1): RAISE_LEFT, ("right", 1): RAISE_RIGHT,
            ("left", -1): LOWER_LEFT, ("right", -1): LOWER_RIGHT}
OUTCOMES = {
    "reached": "Altura pedida atingida.",
    "not_held": "A altura foi atingida mas não se manteve. Pode haver fuga de ar.",
    "implausible": "Leitura de altura fora da gama plausível. Verifica os sensores e as ligações "
                   "mecânicas antes de usar este comando.",
    "no_movement": "Paragem de segurança: as leituras de altura não acompanham o movimento.",
    "wrong_way": "Paragem de segurança: a altura mudou no sentido contrário ao pedido.",
    "overshoot": "Paragem de segurança: a altura passou o valor pedido.",
    "door_open": "Porta aberta. Fecha todas as portas.",
    "vehicle_moving": "As rodas não aparecem paradas na leitura do SLABS.",
    "no_reading": "O SLABS não respondeu a uma leitura necessária.",
    "refused": "O SLABS não confirmou o comando de subida ou descida.",
    "time_limit": "Tempo máximo atingido antes da altura pedida.",
    "stopped": "Parado a pedido.",
    "error": "Falha de comunicação durante o movimento.",
}


def plausible(count: int) -> bool:
    return PLAUSIBLE[0] <= count <= PLAUSIBLE[1]


def checked_mm(value) -> float:
    if type(value) not in (int, float) or not isfinite(value) or not 0 < value <= 1500:
        raise ValueError("A altura deve ser superior a 0 e até 1500 mm.")
    return float(value)


class Calibration:
    """Pairs of sensor counts and measured millimetres for each side."""

    def __init__(self):
        self.points = {side: [] for side in SIDES}

    @classmethod
    def load(cls, path: Path) -> "Calibration":
        calibration = cls()
        if not Path(path).is_file():
            return calibration
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            for side in SIDES:
                for point in data[side]:
                    calibration._append(side, point["count"], point["mm"], point["time"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"Ficheiro de calibração inválido · {path} · {error}") from error
        return calibration

    def save(self, path: Path) -> None:
        path = Path(path)
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            try:
                json.dump(self.points, handle, ensure_ascii=False, indent=2)
                handle.close()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)

    def add(self, counts: dict, measured: dict, time: str) -> None:
        """Pair the counts with the measured sides. Nothing is kept when one side is refused."""
        if not measured:
            raise ValueError("Introduz a altura medida de pelo menos um lado.")
        before = {side: list(points) for side, points in self.points.items()}
        try:
            for side, mm in measured.items():
                self._append(side, counts[side], mm, time)
        except ValueError:
            self.points = before
            raise

    def _append(self, side, count, mm, time) -> None:
        mm = checked_mm(mm)
        if type(count) is not int or not plausible(count):
            raise ValueError(f"Altura {SIDE_TEXT[side]}: a leitura {count} está fora da gama "
                             f"plausível ({PLAUSIBLE[0]} a {PLAUSIBLE[1]}).")
        for point in self.points[side]:
            counts, distance = count - point["count"], mm - point["mm"]
            if abs(counts) >= SCALE_SPAN:
                agrees = SCALE_LIMITS[0] <= distance / counts <= SCALE_LIMITS[1]
            else:
                agrees = abs(distance - MM_PER_COUNT * counts) <= 15
            if not agrees:
                raise ValueError(
                    f"Altura {SIDE_TEXT[side]}: a leitura mudou {counts} contagens e a medição "
                    f"{distance:g} mm. O sensor pode não acompanhar o carro. Se o reparaste ou "
                    "mediste mal antes, apaga a calibração e recomeça.")
        self.points[side] = [*self.points[side], {"count": count, "mm": mm, "time": time}][-MAX_POINTS:]

    def estimated(self, side: str) -> bool:
        counts = [point["count"] for point in self.points[side]]
        return not counts or max(counts) - min(counts) < SCALE_SPAN

    def line(self, side: str) -> tuple[float, float] | None:
        """Return the average count and height, and the scale, as a line through them."""
        points = self.points[side]
        if not points:
            return None
        count, mm = mean(p["count"] for p in points), mean(p["mm"] for p in points)
        scale = MM_PER_COUNT
        if not self.estimated(side):
            scale = (sum((p["count"] - count) * (p["mm"] - mm) for p in points)
                     / sum((p["count"] - count) ** 2 for p in points))
        return mm - scale * count, scale

    def to_mm(self, side: str, count: float) -> float | None:
        line = self.line(side)
        return None if line is None else line[0] + line[1] * count

    def to_count(self, side: str, mm: float) -> int:
        line = self.line(side)
        if line is None:
            raise ValueError(f"Altura {SIDE_TEXT[side]} sem calibração. Mede a altura e usa "
                             "«calibrate», ou indica a altura em contagens.")
        return round((checked_mm(mm) - line[0]) / line[1])


class LiveHeights:
    """Latest heights for the dashboard. The caller holds the lock."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.calibration = Calibration.load(self.path)
        self.clock = monotonic
        self.stop = None
        self.reading, self.sample_clock = None, 0.0
        self.history, self.missed = [], 0

    def start(self) -> None:
        self.stop = Event()
        self.reading, self.history, self.missed = None, [], 0

    def publish(self, heights: dict | None) -> None:
        if heights is None:
            self.missed += 1
            return
        self.missed = 0
        self.sample_clock = self.clock()
        self.reading = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "left": heights["left"], "right": heights["right"]}
        self.history = [*self.history, [heights["left"], heights["right"]]][-60:]

    def add_measurement(self, measured: dict) -> None:
        if self.reading is None or self.clock() - self.sample_clock > CALIBRATION_AGE:
            raise ValueError("Inicia a leitura ao vivo das alturas antes de calibrar.")
        self.calibration.add(self.reading, measured, self.reading["time"])
        self.calibration.save(self.path)

    def clear_calibration(self) -> None:
        self.calibration = Calibration()
        self.path.unlink(missing_ok=True)

    def state(self) -> dict:
        sample = None
        if self.reading:
            sample = {**self.reading,
                      "implausible": [side for side in SIDES if not plausible(self.reading[side])]}
            for side in SIDES:
                mm = self.calibration.to_mm(side, self.reading[side])
                sample[f"{side}_mm"] = (None if mm is None or side in sample["implausible"]
                                        else round(mm))
        return {"active": self.stop is not None,
                "stopping": self.stop is not None and self.stop.is_set(),
                "sample": sample, "history": self.history, "missed": self.missed,
                "calibration": {side: {"points": len(self.calibration.points[side]),
                                       "estimated": self.calibration.estimated(side)}
                                for side in SIDES}}


def read_block(port, lid: int, report, *, sleep, **timing) -> bytes | None:
    sleep(1.0)  # The module tolerates about one frame per second.
    return positive(exchange(port, read_request(lid), report, sleep=sleep, **timing),
                    0x21, lid, report)


def read_heights(port, report, **timing) -> dict | None:
    data = read_block(port, HEIGHTS, report, **timing)
    return None if data is None or len(data) < 2 else decode_heights(data)


def watch_heights(port, bitbang, uart, report, *, stop, publish, quiet=5.0, attempts=2,
                  sleep=real_sleep, clock=monotonic, idle=real_sleep) -> None:
    """Read the heights about once a second until stop is set. Publish None for a lost reply."""
    timing = {"sleep": sleep, "clock": clock, "idle": idle}
    open_session(port, bitbang, uart, report, quiet=quiet, attempts=attempts, **timing)
    missed = 0
    try:
        while not stop.is_set():
            heights = read_heights(port, report, **timing)
            publish(heights)
            missed = 0 if heights else missed + 1
            if missed >= MAX_MISSED:
                raise RuntimeError("O SLABS deixou de responder à leitura das alturas.")
    finally:
        close_session(port, report, **timing)


def safety_problem(port, report, **timing) -> str | None:
    doors = read_block(port, DOORS, report, **timing)
    if not doors:
        return "no_reading"
    if decode_doors(doors)["open"]:
        return "door_open"
    return wheel_problem(port, report, **timing)


def wheel_problem(port, report, **timing) -> str | None:
    speeds = read_block(port, WHEEL_SPEEDS, report, **timing)
    if speeds is None or len(speeds) < 8:
        return "no_reading"
    wheels = [int.from_bytes(speeds[index:index + 2], "little") for index in range(0, 8, 2)]
    if any(abs(wheel - WHEEL_AT_REST) > WHEEL_TOLERANCE for wheel in wheels):
        report(f"Velocidade das rodas (bruto): {wheels}")
        return "vehicle_moving"
    return None


def check_targets(targets: dict, time_limit: float) -> None:
    if not targets or not set(targets) <= set(SIDES):
        raise ValueError("Indica a altura pedida para o lado esquerdo, direito ou ambos.")
    low, high = TARGET_LIMITS
    for side, count in targets.items():
        if type(count) is not int or not low <= count <= high:
            raise ValueError(f"Altura {SIDE_TEXT[side]} pedida fora dos limites: {count} "
                             f"contagens. O intervalo permitido é {low} a {high}.")
    if not 0 < time_limit <= MAX_TIME_LIMIT:
        raise ValueError(f"O tempo máximo deve estar entre 1 e {MAX_TIME_LIMIT} segundos.")


def move_to_height(port, bitbang, uart, report, *, targets, stop=None, time_limit=TIME_LIMIT,
                   quiet=30.0, attempts=3, sleep=real_sleep, clock=monotonic,
                   idle=real_sleep) -> dict:
    """Raise or lower the rear to the target counts of each side, in short pulses.

    Before the first pulse, and after every reading, the doors must be closed, the wheels
    at rest and both heights plausible. A side only ever moves in the direction it started
    in, so the car is not driven up and down around the target.
    """
    check_targets(targets, time_limit)
    stop = stop or Event()
    timing = {"sleep": sleep, "clock": clock, "idle": idle}
    transcript, opened = [], clock()

    def log(line: str) -> None:
        line = f"{clock() - opened:8.3f} {line}"
        transcript.append(line)
        report(line)

    result = {"targets": dict(targets), "outcome": None, "detail": None, "start": None,
              "end": None, "pulses": dict.fromkeys(SIDES, 0), "steps": [], "frames": transcript}

    def measure() -> tuple[dict | None, str | None]:
        """Read the heights and the safety inputs. The second value is a reason to stop."""
        heights = read_heights(port, log, **timing)
        if heights is None:
            heights = read_heights(port, log, **timing)
        if heights is None:
            return None, "no_reading"
        result["start"] = result["start"] or heights
        result["end"] = heights
        result["steps"].append({"time": round(clock() - opened, 1), **heights})
        if not all(plausible(heights[side]) for side in SIDES):
            return heights, "implausible"
        return heights, safety_problem(port, log, **timing)

    def run() -> str:
        heights, problem = measure()
        if problem:
            return problem
        direction = {side: (count > heights[side]) - (count < heights[side])
                     for side, count in targets.items()}
        reference, unseen = dict(heights), dict.fromkeys(SIDES, 0)
        started = clock()
        while True:
            left = {side: (targets[side] - heights[side]) * direction[side] for side in targets}
            pending = [side for side in targets if left[side] > CLOSE_ENOUGH]
            if not pending:
                break
            side = max(pending, key=left.get)
            raising = direction[side] > 0
            command = COMMANDS[side, direction[side]]
            for _ in range(RAISE_BURST if raising and left[side] > NEAR else 1):
                if stop.is_set():
                    return "stopped"
                if clock() - started >= time_limit:
                    return "time_limit"
                sleep(0.95)
                result["pulses"][side] += 1
                unseen[side] += 1
                frames = exchange(port, command, log, timeout=2.0, gap=0.1,
                                  allowed=ALLOWED | {command}, **timing)
                if positive(frames, 0x31, command[2], log) is None:
                    return "refused"
            heights, problem = measure()
            if problem:
                return problem
            moved = (heights[side] - reference[side]) * direction[side]
            if moved <= -PROGRESS:
                return "wrong_way"
            if (heights[side] - targets[side]) * direction[side] > OVERSHOOT:
                return "overshoot"
            if moved >= PROGRESS:
                reference[side], unseen[side] = heights[side], 0
            elif (unseen[side] >= (RAISE_STALL if raising else LOWER_STALL)
                  and (targets[side] - heights[side]) * direction[side] > CLOSE_ENOUGH):
                return "no_movement"
        sleep(SETTLE_SECONDS)
        heights, problem = measure()
        if problem:
            return problem
        held = all(abs(heights[side] - targets[side]) <= TOLERANCE for side in targets)
        return "reached" if held else "not_held"

    open_session(port, bitbang, uart, log, quiet=quiet, attempts=attempts, **timing)
    try:
        result["outcome"] = run()
    except KeyboardInterrupt:
        result["outcome"] = "stopped"
    except OSError as error:
        result["outcome"], result["detail"] = "error", str(error)
    finally:
        close_session(port, log, **timing)
    log(OUTCOMES[result["outcome"]])
    return result


def simulated_operation(kind: str):
    """Return a stand-in for run_usb_operation that never touches the USB cable."""
    from td5_slabs_sim import SimulatedCar

    car = SimulatedCar(**{"normal": {}, "stuck": {"stuck": (130, 132)},
                          "leak": {"leak": 0.6}}[kind])

    def run(url, operation, report=None):
        return operation(car, "bitbang", "uart", lambda line: None,
                         sleep=car.sleep, clock=car.clock, idle=car.sleep)
    return run


def simulated_calibration() -> Calibration:
    calibration = Calibration()
    calibration.add({"left": 120, "right": 122}, {"left": 450, "right": 450}, "simulação")
    calibration.add({"left": 150, "right": 152}, {"left": 492, "right": 492}, "simulação")
    return calibration


def describe(calibration: Calibration, heights: dict | None) -> str:
    if heights is None:
        return "sem resposta"
    parts = []
    for side in SIDES:
        mm = calibration.to_mm(side, heights[side])
        text = f"{SIDE_TEXT[side]} {heights[side]} contagens"
        if not plausible(heights[side]):
            text += " (fora da gama plausível)"
        elif mm is not None:
            text += f" · {mm:.0f} mm" + (" (escala aproximada)" if calibration.estimated(side) else "")
        parts.append(text)
    return ", ".join(parts)


def write_record(path: Path, record: dict) -> None:
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Resultado guardado em {path}")


def requested(args, name: str) -> dict:
    return {side: value for side in SIDES
            if (value := getattr(args, f"{side}_{name}", None)) is not None}


def live(args, calibration) -> int:
    stop, seen, started = Event(), [], monotonic()

    def publish(heights):
        seen.append(heights)
        print(describe(calibration, heights), flush=True)
        if args.seconds and monotonic() - started >= args.seconds:
            stop.set()

    try:
        run_usb_operation(args.url, lambda *cable: watch_heights(
            *cable, stop=stop, publish=publish, quiet=args.quiet), report=lambda line: None)
    except KeyboardInterrupt:
        print("Leitura terminada.")
    return 0


def calibrate(args, calibration, path) -> int:
    if args.reset:
        Calibration().save(path)
        print("Calibração apagada.")
        return 0
    measured = {side: checked_mm(mm) for side, mm in requested(args, "mm").items()}
    if not measured:
        raise ValueError("Indica --left-mm, --right-mm ou ambos.")
    stop, readings = Event(), []

    def publish(heights):
        if heights:
            readings.append(heights)
        if len(readings) >= 4:
            stop.set()

    run_usb_operation(args.url, lambda *cable: watch_heights(
        *cable, stop=stop, publish=publish, quiet=args.quiet), report=lambda line: None)
    counts = {side: [reading[side] for reading in readings] for side in SIDES}
    if any(max(counts[side]) - min(counts[side]) > 2 for side in measured):
        raise ValueError("A altura mudou durante a leitura. Repete com o carro parado.")
    counts = {side: round(mean(values)) for side, values in counts.items()}
    calibration.add(counts, measured, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    calibration.save(path)
    print(f"Calibração guardada · {describe(calibration, counts)}")
    return 0


def set_height(args, calibration) -> int:
    wanted_mm = requested(args, "mm") or ({} if args.mm is None else dict.fromkeys(SIDES, args.mm))
    counts = requested(args, "count")
    if bool(wanted_mm) == bool(counts):
        raise ValueError("Indica a altura em milímetros (--mm, --left-mm, --right-mm) ou em "
                         "contagens (--left-count, --right-count).")
    if args.simulate:
        calibration, operation = simulated_calibration(), simulated_operation(args.simulate)
        print("SIMULAÇÃO · nada é enviado para o carro, os valores são inventados")
    else:
        operation = run_usb_operation
    targets = counts or {side: calibration.to_count(side, mm) for side, mm in wanted_mm.items()}
    check_targets(targets, args.time_limit)
    if wanted_mm and any(calibration.estimated(side) for side in targets):
        print("Aviso: só há uma altura calibrada, por isso os milímetros são aproximados.")
    if not args.simulate and not args.yes:
        raise ValueError("Este comando move o carro. Junta --yes para confirmar que está em piso "
                         "plano, com as portas fechadas e sem ninguém por baixo ou perto dele.")
    print("Pedido · " + ", ".join(f"{SIDE_TEXT[side]} {count} contagens"
                                  for side, count in targets.items()))
    if not args.simulate:
        print("Ctrl+C para parar.", flush=True)
    result = operation(args.url, lambda *cable, **timing: move_to_height(
        *cable, targets=targets, time_limit=args.time_limit, quiet=args.quiet, **timing))
    if result["start"]:
        print(f"Início · {describe(calibration, result['start'])}")
        print(f"Fim · {describe(calibration, result['end'])}")
    print(f"Impulsos · esquerda {result['pulses']['left']}, direita {result['pulses']['right']}")
    print(OUTCOMES[result["outcome"]] + (f" · {result['detail']}" if result["detail"] else ""))
    now = datetime.now(timezone.utc)
    write_record(args.out or Path(f"td5-altura-{now:%Y%m%d-%H%M%S}.json"),
                 {"time": now.isoformat(timespec="seconds"), "simulated": bool(args.simulate),
                  **result})
    return 0 if result["outcome"] == "reached" else 1


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--url", default="ftdi://ftdi:232/1", help="FTDI URL")
    common.add_argument("--calibration", type=Path, default=Path(CALIBRATION_FILE))
    common.add_argument("--quiet", type=float, default=30.0,
                        help="Seconds of bus silence before the first attempt")
    common.add_argument("--out", type=Path, help="JSON file for the result of set")
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("live", parents=[common], help="Show the heights (read only)")
    command.add_argument("--seconds", type=float, default=0, help="Stop after this time")
    command = commands.add_parser("calibrate", parents=[common],
                                  help="Pair the present reading with measured heights (read only)")
    for side in SIDES:
        command.add_argument(f"--{side}-mm", type=float)
    command.add_argument("--reset", action="store_true", help="Erase the saved calibration")
    command = commands.add_parser("set", parents=[common], help="Move the rear to a height")
    command.add_argument("--mm", type=float, help="Same height on both sides")
    for side in SIDES:
        command.add_argument(f"--{side}-mm", type=float)
        command.add_argument(f"--{side}-count", type=int)
    command.add_argument("--time-limit", type=float, default=TIME_LIMIT, help="Seconds")
    command.add_argument("--simulate", choices=("normal", "stuck", "leak"),
                         help="Run against an invented car, without the cable")
    command.add_argument("--yes", action="store_true", help="Confirm that the car may move")
    args = parser.parse_args(argv)
    if not 0 <= args.quiet <= 120:
        parser.error("O silêncio inicial deve estar entre 0 e 120 segundos.")
    try:
        calibration = (Calibration() if getattr(args, "reset", False)
                       else Calibration.load(args.calibration))
        if args.command == "live":
            return live(args, calibration)
        if args.command == "calibrate":
            return calibrate(args, calibration, args.calibration)
        return set_height(args, calibration)
    except ImportError as error:
        parser.exit(1, f"USB dependency unavailable: {error}. Install requirements-usb.txt.\n")
    except KeyboardInterrupt:
        parser.exit(1, "Parado a pedido.\n")
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
