"""Fill-ups, services by distance and saved SLABS readings.

They share the SQLite file of the trips, so that one copy backs up everything. The fuel
figures in that file stay as the ECU gave them. The correction is worked out from the
fill-ups each time and only changes what is shown.
"""

import csv
import io
import json
from datetime import datetime, timezone
from math import isfinite

from td5_trips import MAX_ODOMETER_KM

# Choices of this project, not Land Rover values.
MIN_INTERVAL_KM = 100       # below this, how full the tank was weighs more than the consumption
COVERAGE = (0.8, 1.15)      # recorded kilometres, as a share of those on the odometer
PLAUSIBLE_FACTOR = (0.5, 2)
INTERVALS_USED = 3          # latest comparisons in the correction
MAX_LITERS = 200
SERVICE_WARNING_KM = 500
MAX_SERVICE_KM = 500_000
HISTORY_SHOWN = 50

FUEL_FIELDS = ("fuel_lph", "fuel_l100", "rolling_l100", "trip_l100", "trip_liters")

SCHEMA = """
CREATE TABLE IF NOT EXISTS fillups (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, km REAL NOT NULL, liters REAL NOT NULL,
    full INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, interval_km REAL NOT NULL);
CREATE TABLE IF NOT EXISTS service_log (
    service_id INTEGER NOT NULL, at REAL NOT NULL, km REAL NOT NULL);
CREATE TABLE IF NOT EXISTS slabs_readings (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, reading TEXT NOT NULL);
"""


def number(value, low, high, message):
    """Return a finite number with low < value <= high, or raise ValueError."""
    if type(value) not in (int, float) or not isfinite(value) or not low < value <= high:
        raise ValueError(message)
    return value


def corrected(values, correction):
    """Return a copy with the fuel fields multiplied by the correction, when there is one."""
    if not correction:
        return dict(values)
    return {key: round(value * correction["factor"], 4) if key in FUEL_FIELDS and value is not None else value
            for key, value in values.items()}


def fault_names(block):
    return None if block is None else [f"{fault['byte']}.{fault['bit']}" for fault in block["faults"]]


class Logbook:
    """Not thread safe: the dashboard calls it while holding its own lock."""

    def __init__(self, trips):
        self.trips = trips
        self.revision = 0     # changes when the page has to ask for the lists again
        self._correction = (None, None)
        self._services = (None, [])

    def _run(self, work):
        def with_schema(db):
            db.executescript(SCHEMA)
            return work(db)
        return self.trips._run(with_schema)

    def _rows(self, query, values=()):
        if not self.trips.path.is_file():
            return []
        return [dict(row) for row in self._run(lambda db: db.execute(query, values).fetchall())]

    def delete(self, kind, item_id):
        if kind not in ("fillups", "services") or type(item_id) is not int:
            raise ValueError("Registo desconhecido.")

        def work(db):
            if kind == "services":
                db.execute("DELETE FROM service_log WHERE service_id = ?", (item_id,))
            return db.execute(f"DELETE FROM {kind} WHERE id = ?", (item_id,)).rowcount

        if not self.trips.path.is_file() or not self._run(work):
            raise ValueError("Registo desconhecido.")
        self.revision += 1

    # Fill-ups

    def add_fillup(self, data, now):
        km = number(data.get("km"), 0, MAX_ODOMETER_KM - 1, "Introduz os quilómetros mostrados no quadrante.")
        liters = number(data.get("liters"), 0, MAX_LITERS, f"Introduz os litros, até {MAX_LITERS}.")
        at = number(data.get("at"), 0, now + 60, "A data do abastecimento não pode estar no futuro.")
        full = data.get("full")
        if type(full) is not bool:
            raise ValueError("Indica se o depósito ficou cheio.")
        for other in self._rows("SELECT at, km FROM fillups"):
            if at == other["at"] or (at > other["at"]) != (km > other["km"]):
                raise ValueError("A data e os quilómetros não batem certo com outro abastecimento "
                                 f"({other['km']:.0f} km).")
        self._run(lambda db: db.execute("INSERT INTO fillups (at, km, liters, full) VALUES (?, ?, ?, ?)",
                                        (at, km, liters, full)))
        self.revision += 1
        reading = self.trips.reading
        if reading is None or at >= reading["set_at"]:
            self.trips.set_odometer(km, at, self.trips.tracked(at, now)[0])

    def fillups(self):
        """Every fill-up, newest first. A full one is compared with what the app estimated."""
        rows = self._rows("SELECT * FROM fillups ORDER BY at")
        start, liters = None, 0
        for row in rows:
            row.update(full=bool(row["full"]), problem=None, liters_used=None, distance=None,
                       l100=None, estimated_l100=None)
            liters += row["liters"]
            if not row["full"]:
                continue
            if start:
                self._compare(row, start, liters)
            start, liters = row, 0
        return rows[::-1]

    def _compare(self, row, start, liters):
        distance = row["km"] - start["km"]
        tracked, estimated = self.trips.tracked(start["at"], row["at"])
        row.update(liters_used=round(liters, 2), distance=distance, l100=100 * liters / distance)
        if tracked and estimated:
            row["estimated_l100"] = 100 * estimated / tracked
        coverage = tracked / distance
        if distance < MIN_INTERVAL_KM:
            row["problem"] = f"menos de {MIN_INTERVAL_KM} km desde o anterior"
        elif not COVERAGE[0] <= coverage <= COVERAGE[1]:
            row["problem"] = f"a app registou {coverage:.0%} dos quilómetros"
        elif not row["estimated_l100"] or not (
                PLAUSIBLE_FACTOR[0] <= row["l100"] / row["estimated_l100"] <= PLAUSIBLE_FACTOR[1]):
            row["problem"] = "diferença demasiado grande, confirma os litros e os quilómetros"

    def correction(self):
        """How much more fuel the car used than the ECU suggested, or None without a comparison."""
        key = (self.revision, self.trips.revision)
        if self._correction[0] != key:
            used = [row for row in self.fillups() if row["l100"] and not row["problem"]][:INTERVALS_USED]
            result = None
            if used:
                expected = sum(row["estimated_l100"] * row["distance"] / 100 for row in used)
                result = {"factor": round(sum(row["liters_used"] for row in used) / expected, 4),
                          "intervals": len(used)}
            self._correction = (key, result)
        return self._correction[1]

    def export_fillups(self):
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(("data_utc", "km", "litros", "deposito_cheio", "l_100km_real",
                         "l_100km_estimado", "motivo_sem_comparacao"))
        for row in self.fillups():
            writer.writerow((datetime.fromtimestamp(row["at"], timezone.utc).isoformat(timespec="seconds"),
                             f"{row['km']:.10g}", row["liters"],
                             "sim" if row["full"] else "não",
                             "" if row["l100"] is None else round(row["l100"], 2),
                             "" if row["estimated_l100"] is None else round(row["estimated_l100"], 2),
                             row["problem"] or ""))
        return buffer.getvalue().encode()

    # Services

    def _distance(self, km):
        """The given distance, or the current total when none is given."""
        if km is None:
            total = self.trips.odometer()
            if total is None:
                raise ValueError("Indica os quilómetros do serviço ou acerta primeiro os quilómetros totais.")
            return round(total["km"])
        return number(km, -1, MAX_ODOMETER_KM - 1, "Introduz os quilómetros a que o serviço foi feito.")

    def add_service(self, data, now):
        name = data.get("name")
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 80:
            raise ValueError("Escreve o nome do serviço, até 80 caracteres.")
        interval = number(data.get("interval_km"), 0, MAX_SERVICE_KM, "Introduz o intervalo em quilómetros.")
        km = self._distance(data.get("last_km"))
        if km < 0:
            raise ValueError("Introduz os quilómetros a que o serviço foi feito.")

        def work(db):
            service = db.execute("INSERT INTO services (name, interval_km) VALUES (?, ?)",
                                 (name.strip(), interval)).lastrowid
            db.execute("INSERT INTO service_log VALUES (?, ?, ?)", (service, now, km))

        self._run(work)
        self.revision += 1

    def service_done(self, data, now):
        service = next((item for item in self.services() if item["id"] == data.get("id")), None)
        if service is None:
            raise ValueError("Serviço desconhecido.")
        km = self._distance(data.get("km"))
        if km < service["history"][0]["km"]:
            raise ValueError("Os quilómetros são inferiores aos do último serviço.")
        self._run(lambda db: db.execute("INSERT INTO service_log VALUES (?, ?, ?)", (service["id"], now, km)))
        self.revision += 1

    def services(self):
        """Every service with its history, the one due first at the top."""
        if self._services[0] != self.revision:   # the page asks every second, so read the file only once
            services = self._rows("SELECT * FROM services")
            for service in services:
                service["history"] = self._rows(
                    "SELECT at, km FROM service_log WHERE service_id = ? ORDER BY km DESC, at DESC",
                    (service["id"],))
                service["due_km"] = service["history"][0]["km"] + service["interval_km"]
            self._services = (self.revision, sorted(services, key=lambda service: service["due_km"]))
        total = self.trips.odometer()
        return [{**service, "remaining_km": None if total is None else round(service["due_km"] - total["km"])}
                for service in self._services[1]]

    def reminders(self):
        return [{"name": service["name"], "remaining_km": service["remaining_km"]} for service in self.services()
                if service["remaining_km"] is not None and service["remaining_km"] <= SERVICE_WARNING_KM]

    # SLABS readings

    def add_slabs(self, reading, at):
        self._run(lambda db: db.execute("INSERT INTO slabs_readings (at, reading) VALUES (?, ?)",
                                        (at, json.dumps(reading, ensure_ascii=False))))
        self.revision += 1

    def slabs_readings(self, limit=-1):
        return [{"at": row["at"], **json.loads(row["reading"])} for row in self._rows(
            "SELECT at, reading FROM slabs_readings ORDER BY at DESC, id DESC LIMIT ?", (limit,))]

    def latest_slabs(self):
        latest = self.slabs_readings(1)
        return latest[0] if latest else None

    def slabs_history(self):
        """A short line per reading, newest first, with the stored faults that came and went."""
        entries, known = [], None
        for reading in self.slabs_readings(HISTORY_SHOWN)[::-1]:
            logged = fault_names(reading.get("logged_faults"))
            height = (reading.get("heights") or [{}])[-1]
            compare = logged is not None and known is not None
            entries.append({
                "at": reading["at"], "logged": logged, "current": fault_names(reading.get("current_faults")),
                "appeared": [name for name in logged if name not in known] if compare else [],
                "gone": [name for name in known if name not in logged] if compare else [],
                "left": height.get("left"), "right": height.get("right"),
                "battery_v": (reading.get("engine") or [{}])[-1].get("battery_v")})
            known = logged if logged is not None else known
        return entries[::-1]
