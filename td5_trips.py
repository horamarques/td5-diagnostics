"""Saved trips and total kilometres, kept in a local SQLite file.

The engine ECU reports speed and injection, not distance, so both distance and fuel are
integrated from the monitoring samples. The odometer has no published request. Its value is
typed in once and every recorded kilometre is added to it.
"""

import csv
import io
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from math import isfinite

NORMAL_STEP = 5      # seconds between samples, above which the distance counts as estimated
MAX_STEP = 60        # longest gap that is bridged with the mean of the readings around it
TRIP_PAUSE = 600     # a longer pause than this starts another trip
SAVE_INTERVAL = 10   # seconds between saved points, the most that a power cut can lose
MIN_TRIP_KM = 0.1    # shorter trips are not kept in the history
MAX_ODOMETER_KM = 1_000_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY, started_at REAL NOT NULL, last_at REAL NOT NULL,
    km REAL, liters REAL, seconds REAL NOT NULL, idle_seconds REAL NOT NULL, max_speed REAL,
    missing_seconds REAL NOT NULL, estimated_km REAL NOT NULL, last_speed REAL,
    closed INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS points (
    trip_id INTEGER NOT NULL, at REAL NOT NULL, speed REAL, fuel_lph REAL, coolant REAL);
CREATE INDEX IF NOT EXISTS points_by_trip ON points (trip_id, at);
CREATE TABLE IF NOT EXISTS odometer (
    id INTEGER PRIMARY KEY, set_at REAL NOT NULL, km REAL NOT NULL, added REAL NOT NULL,
    difference REAL);
"""
TRIP_FIELDS = ("started_at", "last_at", "km", "liters", "seconds", "idle_seconds", "max_speed",
               "missing_seconds", "estimated_km", "last_speed", "closed")


def consumption(km, liters):
    return round(100 * liters / km, 2) if km and km >= MIN_TRIP_KM and liters is not None else None


def average_speed(km, seconds):
    return round(3600 * km / seconds, 1) if km is not None and seconds else None


def share(points, field, start, end):
    """The part of a trip total that belongs between two moments, taken from its saved points."""
    inside = total = 0
    known = [(point["at"], point[field]) for point in points if point[field] is not None]
    for (before, first), (after, second) in zip(known, known[1:]):
        elapsed = after - before
        if 0 < elapsed <= MAX_STEP:
            area = (first + second) / 2
            total += area * elapsed
            inside += area * max(0, min(after, end) - max(before, start))
    return inside / total if total else 0


class TripStore:
    """Not thread safe: the dashboard calls it while holding its own lock."""

    def __init__(self, path):
        self.path = path
        self.current = None   # the open trip, as one row of the trips table
        self.reading = None   # the latest odometer reading
        self.marks = {}       # field: (time, value) of the latest known reading
        self.pending = []     # points that are not saved yet
        self.saved_at = None
        self.error = None
        self.revision = 0     # changes when the page has to ask for the history again
        if path.is_file():
            try:
                self._load()
            except OSError as error:
                self.error = str(error)

    def _run(self, work):
        try:
            with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
                db.row_factory = sqlite3.Row
                db.executescript(SCHEMA)
                return work(db)
        except sqlite3.Error as error:
            raise OSError(f"Falha no ficheiro de viagens · {error}") from error

    def _load(self):
        def work(db):
            return (db.execute("SELECT * FROM trips WHERE closed = 0 ORDER BY id DESC LIMIT 1").fetchone(),
                    db.execute("SELECT * FROM odometer ORDER BY id DESC LIMIT 1").fetchone())

        trip, reading = self._run(work)
        self.reading = dict(reading) if reading else None
        if trip:
            self.current = dict(trip)
            if trip["last_speed"] is not None:
                self.marks["speed"] = (trip["last_at"], trip["last_speed"])

    def _step(self, field, now, value):
        """Return the seconds since the last reading of a field, and that reading."""
        before, previous = self.marks.get(field, (now, value))
        self.marks[field] = (now, value)
        return max(0, now - before), previous

    def sample(self, values, now):
        speed, rpm, fuel = values.get("speed"), values.get("rpm"), values.get("fuel_lph")
        if not speed and not rpm:
            if rpm == 0:
                self.marks.clear()   # the engine is stopped, so nothing has to be bridged
            return
        if self.current and abs(now - self.current["last_at"]) > TRIP_PAUSE:
            self.close()
        if self.current is None:
            self.marks.clear()
            self.saved_at = None
            self.current = {"id": None, "started_at": now, "last_at": now, "km": None, "liters": None,
                            "seconds": 0, "idle_seconds": 0, "max_speed": None, "missing_seconds": 0,
                            "estimated_km": 0, "last_speed": None, "closed": 0}
        trip = self.current
        trip["last_at"] = max(trip["last_at"], now)
        running, _ = self._step("running", now, True)
        if running <= MAX_STEP:
            trip["seconds"] += running
            if speed == 0:
                trip["idle_seconds"] += running
        if speed is not None:
            elapsed, previous = self._step("speed", now, speed)
            distance = 0
            if elapsed <= MAX_STEP:
                distance = (previous + speed) / 2 * elapsed / 3600
                if elapsed > NORMAL_STEP:
                    trip["estimated_km"] += distance
            elif previous or speed:
                trip["missing_seconds"] += elapsed
            trip["km"] = (trip["km"] or 0) + distance
            trip["max_speed"] = max(trip["max_speed"] or 0, speed)
            trip["last_speed"] = speed
            if self.reading:
                self.reading["added"] += distance
        if fuel is not None:
            elapsed, previous = self._step("fuel", now, fuel)
            burned = (previous + fuel) / 2 * elapsed / 3600 if elapsed <= MAX_STEP else 0
            trip["liters"] = (trip["liters"] or 0) + burned
        if self.saved_at is None or abs(now - self.saved_at) >= SAVE_INTERVAL:
            self.pending.append((now, speed, fuel, values.get("coolant")))
            self.saved_at = now
            self.flush()

    def flush(self):
        """Save the open trip. A failure is kept in error and retried with the next point."""
        trip, reading = self.current, self.reading
        if trip is None:
            return

        def work(db):
            row = [trip[field] for field in TRIP_FIELDS]
            trip_id = trip["id"]
            if trip_id is None:
                marks = ", ".join("?" * len(row))
                trip_id = db.execute(
                    f"INSERT INTO trips ({', '.join(TRIP_FIELDS)}) VALUES ({marks})", row).lastrowid
            else:
                changes = ", ".join(f"{field} = ?" for field in TRIP_FIELDS)
                db.execute(f"UPDATE trips SET {changes} WHERE id = ?", (*row, trip_id))
            db.executemany("INSERT INTO points VALUES (?, ?, ?, ?, ?)",
                           [(trip_id, *point) for point in self.pending])
            if reading:
                db.execute("UPDATE odometer SET added = ? WHERE id = ?", (reading["added"], reading["id"]))
            return trip_id

        try:
            trip["id"] = self._run(work)
        except OSError as error:
            self.error = str(error)
        else:
            self.pending.clear()
            self.error = None

    def close(self):
        """End the open trip, so that the next sample starts another."""
        if self.current is None:
            return
        self.current["closed"] = 1
        self.flush()
        trip, self.current = self.current, None
        self.marks.clear()
        self.pending.clear()
        self.revision += 1
        if trip["id"] is not None and trip["km"] is not None and trip["km"] < MIN_TRIP_KM:
            try:
                self._remove(trip["id"])
            except OSError as error:
                self.error = str(error)

    def _remove(self, trip_id):
        def work(db):
            db.execute("DELETE FROM points WHERE trip_id = ?", (trip_id,))
            return db.execute("DELETE FROM trips WHERE id = ?", (trip_id,)).rowcount

        return self._run(work) if self.path.is_file() else 0

    def delete(self, trip_id):
        """Remove a trip from the history. The total kilometres stay, because they were driven."""
        self.flush()   # keeps the kilometres of the last seconds in the total
        if type(trip_id) is not int or not self._remove(trip_id):
            raise ValueError("Viagem desconhecida.")
        if self.current and self.current["id"] == trip_id:
            self.current = None
            self.pending.clear()
        self.revision += 1

    def summary(self):
        """The open trip, with the field names used by the dashboard."""
        trip = self.current
        if trip is None:
            return {}
        return {
            "trip_km": None if trip["km"] is None else round(trip["km"], 3),
            "trip_liters": None if trip["liters"] is None else round(trip["liters"], 4),
            "trip_minutes": round(trip["seconds"] / 60, 2),
            "idle_minutes": round(trip["idle_seconds"] / 60, 2),
            "trip_speed": average_speed(trip["km"], trip["seconds"]),
            "trip_l100": consumption(trip["km"], trip["liters"]),
        }

    def trips(self):
        """Every trip worth keeping, newest first."""
        if not self.path.is_file():
            return []
        rows = self._run(lambda db: db.execute(
            "SELECT * FROM trips WHERE km IS NULL OR km >= ? ORDER BY started_at DESC", (MIN_TRIP_KM,)).fetchall())
        return [{**dict(row), "l100": consumption(row["km"], row["liters"]),
                 "average_speed": average_speed(row["km"], row["seconds"])} for row in rows]

    def points(self, trip_id):
        if not self.path.is_file():
            return []
        rows = self._run(lambda db: db.execute(
            "SELECT * FROM points WHERE trip_id = ? ORDER BY at", (trip_id,)).fetchall())
        return [{"minute": round((row["at"] - rows[0]["at"]) / 60, 2), "speed": row["speed"],
                 "fuel_lph": row["fuel_lph"], "coolant": row["coolant"]} for row in rows]

    def tracked(self, start, end):
        """Kilometres and estimated litres recorded between two moments, also inside a trip."""
        if not self.path.is_file():
            return 0, 0
        self.flush()

        def work(db):
            trips = db.execute("SELECT * FROM trips WHERE last_at > ? AND started_at < ?", (start, end)).fetchall()
            return [(trip, [] if start <= trip["started_at"] and trip["last_at"] <= end else db.execute(
                "SELECT at, speed, fuel_lph FROM points WHERE trip_id = ? ORDER BY at", (trip["id"],)).fetchall())
                for trip in trips]

        km = liters = 0
        for trip, points in self._run(work):
            whole = start <= trip["started_at"] and trip["last_at"] <= end
            km += (trip["km"] or 0) * (1 if whole else share(points, "speed", start, end))
            liters += (trip["liters"] or 0) * (1 if whole else share(points, "fuel_lph", start, end))
        return km, liters

    def export(self, correction=None):
        def stamp(value):
            return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")

        def rounded(value, digits):
            return "" if value is None else round(value, digits)

        def corrected(value):
            return "" if value is None or not correction else round(value * correction["factor"], 2)

        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(("inicio_utc", "fim_utc", "km", "minutos", "minutos_ralenti", "velocidade_media",
                         "velocidade_maxima", "litros_estimados", "l_100km", "minutos_sem_dados", "km_estimados",
                         "litros_corrigidos", "l_100km_corrigido"))
        for trip in self.trips():
            writer.writerow((stamp(trip["started_at"]), stamp(trip["last_at"]), rounded(trip["km"], 2),
                             rounded(trip["seconds"] / 60, 1), rounded(trip["idle_seconds"] / 60, 1),
                             rounded(trip["average_speed"], 1), rounded(trip["max_speed"], 0),
                             rounded(trip["liters"], 2), rounded(trip["l100"], 2),
                             rounded(trip["missing_seconds"] / 60, 1), rounded(trip["estimated_km"], 2),
                             corrected(trip["liters"]), corrected(trip["l100"])))
        return buffer.getvalue().encode()

    def odometer(self):
        if self.reading is None:
            return None
        return {"km": round(self.reading["km"] + self.reading["added"], 1), "set_km": self.reading["km"],
                "set_at": self.reading["set_at"], "added": round(self.reading["added"], 1),
                "difference": self.reading["difference"]}

    def set_odometer(self, km, now, added=0):
        """Take the value shown on the dashboard of the car as the new total.

        added is the distance already driven since the value was read.
        """
        if type(km) not in (int, float) or not isfinite(km) or not 0 <= km < MAX_ODOMETER_KM:
            raise ValueError("Introduz os quilómetros mostrados no quadrante, entre 0 e 999 999.")
        total = self.odometer()
        reading = {"set_at": now, "km": km, "added": added,
                   "difference": round(km + added - total["km"], 1) if total else None}
        reading["id"] = self._run(lambda db: db.execute(
            "INSERT INTO odometer (set_at, km, added, difference) VALUES (:set_at, :km, :added, :difference)",
            reading).lastrowid)
        self.reading = reading
        self.revision += 1
