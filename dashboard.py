"""Local Discovery II dashboard, USB check and telemetry recording."""

import argparse
import csv
import io
import json
import re
import time
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from functools import partial
from math import isfinite, sin
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread

import td5_slabs
from td5 import decode_coolant
from td5_ecu_config import MODULES, validate_draft
from td5_logbook import Logbook, corrected
from td5_height import CALIBRATION_FILE, LiveHeights, watch_heights
from td5_sls import sensor_supply_status
from td5_trips import TripStore
from td5_usb import (
    engine_readings, read_engine_fault_snapshot,
    read_engine_identity, read_temperature_frame, run_usb_operation, run_usb_probe,
)

WEB = Path(__file__).with_name("web")
FIELDS = (
    "time", "source", "coolant", "rpm", "battery", "boost", "left_v", "right_v",
    "sls", "alarms", "speed", "inlet_temp", "fuel_temp", "ambient_temp", "map",
    "throttle", "left_height", "right_height", "compressor_v", "left_valve_v",
    "right_valve_v", "exhaust_valve_v", "maf", "ambient_pressure", "injection",
    "fuel_lph", "fuel_l100", "trip_l100", "trip_km", "trip_liters",
    "trip_minutes", "idle_minutes", "trip_speed", "note",
    "pedal_1", "pedal_2", "pedal_3", "pedal_4", "pedal_supply",
    "cylinder_1", "cylinder_2", "cylinder_3", "cylinder_4", "cylinder_5",
    "egr_command", "wastegate_command", "brake_primary", "brake_secondary", "clutch",
    "transfer_low", "cruise_main", "cruise_resume", "cruise_set", "ac_clutch_request",
    "ac_fan_request", "maf_mass", "map_mass", "driver_demand", "smoke_limit", "torque_limit", "idle_demand",
    "ac_fan_drive", "main_relay", "fuel_pump_relay", "ac_clutch_drive",
    "mil_on", "glow_lamp", "glow_relay", "idle_error", "egr_inlet",
    "map_direct", "ambient_direct", "battery_direct", "maf_sensor_v", "rolling_l100",
    "fault_code", "fault_state", "fault_count", "fault_description",
    "left_height_mm", "right_height_mm",
    "fault_phase", "fault_frame",
)
CYLINDER_FIELDS = tuple(f"cylinder_{index}" for index in range(1, 6))
FAULT_PHASES = ("Leitura livre", "Ignição ligada, antes do arranque", "Ao ralenti, após o arranque")
DIESEL_KG_PER_L = 0.835
DEFAULT_USB_URL = "ftdi://ftdi:232/1"
PANEL_FIELDS = ("coolant", "rpm", "battery", "boost")
LOG_FIELDS = tuple(field for field in FIELDS if field not in ("time", "source", "alarms", "note") and not field.startswith("fault_"))
DEFAULT_PREFS = {
    "theme": "night", "temperature": "C", "pressure": "bar", "chart": "coolant",
    "cards": list(PANEL_FIELDS), "log_fields": list(LOG_FIELDS),
    "year": "", "gearbox": "unknown", "sls": "unknown", "ace": "unknown",
    # Alert limits. Normal coolant is about 86 to 97 °C. Boost is relative to the atmosphere:
    # full load gives about 1.0 to 1.2 bar and the ECU cuts fuel at about 1.42 bar.
    "coolant_max": 105, "battery_min": 12.0, "charging_min": 13.0, "boost_max": 1.3,
    "alert_seconds": 3, "alert_sound": "yes",
    # Red lines that only colour the dials. 4850 rpm is the maximum governed speed in the workshop
    # manual. The two temperatures are estimates: no published Td5 limit was found.
    "rpm_max": 4850, "inlet_temp_max": 80, "fuel_temp_max": 90,
    # Engine fault codes known to be present on this car, such as 01-7 and 05-7 with the MAF
    # unplugged, so that a new fault stands out in the list.
    "expected_faults": "", "auto_record": "yes",
}
# Kept for the live charts, which ask for the samples they do not have yet.
LIVE_SECONDS = 15 * 60
LIVE_FIELDS = ("coolant", "rpm", "battery", "boost", "speed", "maf", "fuel_lph")
LIVE_REQUEST = re.compile(r"/api/live(?:\?series=(\w{1,20})&after=(\d{1,15}))?")
TRIP_POINTS = re.compile(r"/api/trips/(\d{1,9})")
FAULT_CODE = re.compile(r"\d{2}-[1-8]")
ALERT_RULES = (
    ("coolant_max", "coolant", "Temperatura do líquido acima do limite", 1),
    ("battery_min", "battery", "Tensão da bateria abaixo do limite", -1),
    ("charging_min", "battery", "Alternador sem carregar", -1),
    ("boost_max", "boost", "Pressão do turbo acima do limite", 1),
)
ALERT_LIMITS = tuple(rule[0] for rule in ALERT_RULES)
GAUGE_LIMITS = ("rpm_max", "inlet_temp_max", "fuel_temp_max")
RUNNING_RPM = 600  # Above cranking speed, so the alternator should be charging.
# A lost reply can delay a sample by several seconds. A longer gap restarts the alert timers.
MAX_SAMPLE_GAP = 10
# Seconds to wait before each attempt to reopen a lost engine session. The last one repeats.
RECONNECT_DELAYS = (2, 5, 10, 15)
PID_PROBLEM = re.compile(r"PID ([0-9A-F]{2}): (.*)")
ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript"),
          "/conducao": ("drive.html", "text/html"), "/drive.css": ("drive.css", "text/css"),
          "/drive.js": ("drive.js", "text/javascript"),
          "/gauges.js": ("gauges.js", "text/javascript"),
          "/alerts.js": ("alerts.js", "text/javascript"),
          "/chart.js": ("chart.js", "text/javascript"),
          "/live.js": ("live.js", "text/javascript"),
          "/logbook.js": ("logbook.js", "text/javascript"),
          "/heights.js": ("heights.js", "text/javascript"),
          "/trips.js": ("trips.js", "text/javascript"),
          "/maps.mjs": ("maps.mjs", "text/javascript")}


class Dashboard:
    def __init__(self, log: Path, config: Path | None = None):
        self.log = log
        self.config = config if config is not None else log.with_suffix(".config.json")
        self.usb_url = DEFAULT_USB_URL
        self.preferences = DEFAULT_PREFS.copy()
        self.alert_since = {}
        self.app_alerts = []
        self.trip_active = False
        # Trips made with the car. The demonstration only uses the counters below.
        self.trips = TripStore(log.with_suffix(".viagens.db"))
        self.logbook = Logbook(self.trips)
        self.ecu_drafts = {}
        if self.config.is_file():
            data = json.loads(self.config.read_text(encoding="utf-8"))
            self.usb_url = validated_usb_url(data["usb_url"])
            preferences = dict(data.get("preferences", {}))
            if not data.get("alert_defaults_applied"):
                # Before the defaults existed, an empty limit meant that none had been chosen.
                for key in ALERT_LIMITS:
                    if preferences.get(key) is None:
                        preferences.pop(key, None)
            self.preferences = validated_preferences(preferences)
            self.ecu_drafts = {
                key: validate_draft(key, value) for key, value in data.get("ecu_drafts", {}).items()
            }
        self.diagnostic = {}
        self.engine_faults = None
        self.engine_identity = None
        self.slabs = self.load_slabs()
        self.heights = LiveHeights(log.with_name(CALIBRATION_FILE))
        self.live_sample = {}
        self.live_history = []
        self.series = deque()   # (milliseconds, *LIVE_FIELDS), as read from the ECU
        self.series_id = 0
        self.monitor_stop = None
        self.reconnecting = False
        self.lock = Lock()
        self.mode = "offline"
        self.connection = "Por ligar"
        self.busy = False
        self.recording = False
        self.detail = []
        self.manual = self.load_manual()
        self.sls_faults = self.load_sls_faults()
        self.notes = self.load_notes()
        self.engine_fault_history = self.load_engine_fault_history()
        self.history = []
        self.last_tick = -1
        self.start = time.monotonic()
        self.trip_fuel = self.trip_distance = 0.0
        self.trip_seconds = self.idle_seconds = 0

    def load_manual(self):
        if not self.log.is_file():
            return {}
        with self.log.open(encoding="utf-8", newline="") as handle:
            latest = {}
            for row in csv.DictReader(handle):
                if row.get("source") == "manual":
                    latest = row
        if not latest:
            return {}
        readings = {"time": latest["time"], "sls": latest["sls"] == "True"}
        for field in ("left_v", "right_v", "left_height_mm", "right_height_mm"):
            if latest.get(field):
                readings[field] = float(latest[field])
        return readings

    def load_sls_faults(self):
        if not self.log.is_file():
            return []
        with self.log.open(encoding="utf-8", newline="") as handle:
            return [row for row in csv.DictReader(handle) if row.get("source") == "slabs_manual"][-50:]

    def load_notes(self):
        if not self.log.is_file():
            return []
        with self.log.open(encoding="utf-8", newline="") as handle:
            return [{"time": row["time"], "note": row["note"]} for row in csv.DictReader(handle)
                    if row.get("source") == "note"][-50:]

    def load_slabs(self):
        """The last saved reading, with its own date, so that closing the app does not lose it."""
        try:
            reading = self.logbook.latest_slabs()
        except (OSError, ValueError) as error:
            self.trips.error = self.trips.error or str(error)
            return None
        if reading:
            reading.pop("at")
        return reading

    def new_series(self):
        self.series.clear()
        self.series_id = int(time.time() * 1000)

    def add_live(self, values, now):
        stamp = int(now * 1000)
        if self.series:
            stamp = max(stamp, self.series[-1][0] + 1)
        self.series.append((stamp, *(values.get(field) for field in LIVE_FIELDS)))
        while stamp - self.series[0][0] > LIVE_SECONDS * 1000:
            self.series.popleft()

    def live_series(self, series=None, after=0):
        """Samples newer than after, or all of them when the page followed another series."""
        with self.lock:
            if series != str(self.series_id):
                after = 0
            correction = None if self.mode == "demo" else self.fuel_correction()
            samples = [list(row) for row in self.series if row[0] > after]
            fuel = LIVE_FIELDS.index("fuel_lph") + 1
            if correction:
                for row in samples:
                    if row[fuel] is not None:
                        row[fuel] = round(row[fuel] * correction["factor"], 4)
            return {"series": str(self.series_id), "fields": ["time", *LIVE_FIELDS], "samples": samples}

    def fuel_correction(self):
        try:
            return self.logbook.correction()
        except OSError as error:
            self.trips.error = str(error)
            return None

    def service_reminders(self):
        try:
            return self.logbook.reminders()
        except OSError as error:
            self.trips.error = str(error)
            return []

    def logbook_lists(self):
        with self.lock:
            return {"fillups": self.logbook.fillups(), "services": self.logbook.services(),
                    "slabs": self.logbook.slabs_history(), "notes": self.notes[::-1]}

    def probe(self, url, *, read=False):
        try:
            if read:
                frame = run_usb_operation(url, read_temperature_frame, report=self.trace)
                self.finish_probe("Temperatura lida da ECU", coolant=decode_coolant(frame))
                return
            keywords = run_usb_probe(url, report=self.trace)
        except ImportError:
            self.finish_probe("Instala requirements-usb.txt e libusb")
        except (OSError, RuntimeError, ValueError) as error:
            self.finish_probe(f"Falha USB · {error}")
        else:
            self.finish_probe("Motor respondeu · teste USB concluído", keywords=keywords)

    def read_identity(self, url):
        try:
            identity = run_usb_operation(url, read_engine_identity, report=self.trace)
        except ImportError:
            self.finish_probe("Instala requirements-usb.txt e libusb")
        except (OSError, RuntimeError, ValueError) as error:
            self.finish_probe(f"Falha a ler identificação da ECU · {error}")
        else:
            with self.lock:
                self.engine_identity = {**identity, "source": "usb",
                                        "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            self.finish_probe("Identificação da ECU lida")

    def load_engine_fault_history(self):
        if not self.log.is_file():
            return []
        with self.log.open(encoding="utf-8", newline="") as handle:
            rows = deque((row for row in csv.DictReader(handle)
                          if row.get("source") == "engine_fault_usb"), maxlen=50)
        return [{"time": row["time"], "phase": row["fault_phase"],
                 "codes": row["fault_code"].split(), "frame": row["fault_frame"],
                 "rpm": int(float(row["rpm"])) if row["rpm"] else None,
                 "battery": float(row["battery"]) if row["battery"] else None}
                for row in rows]

    def read_faults(self, url, phase):
        try:
            frame, codes, values = run_usb_operation(url, read_engine_fault_snapshot, report=self.trace)
            report = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "phase": phase, "codes": codes, "frame": frame.hex(" ").upper(),
                      "rpm": values.get("rpm"), "battery": values.get("battery")}
            with self.lock:
                self.engine_faults = {"module": "Lucas Td5", "source": "usb", **report}
                self.append({"source": "engine_fault_usb", "time": report["time"],
                             "fault_phase": phase, "fault_code": " ".join(codes),
                             "fault_frame": report["frame"], **values})
                self.engine_fault_history.append(report)
                del self.engine_fault_history[:-50]
        except ImportError:
            self.finish_probe("Instala requirements-usb.txt e libusb")
        except (OSError, RuntimeError, ValueError) as error:
            self.finish_probe(f"Falha ao ler códigos do motor · {error}")
        else:
            self.finish_probe("Códigos do motor lidos")

    def read_slabs(self, url):
        try:
            result = run_usb_operation(url, partial(
                td5_slabs.read_slabs, quiet=5, attempts=2, samples=1, engine_samples=1,
                settings=True, abs_inputs=True, identity=True), report=self.trace)
        except ImportError:
            self.finish_probe("Instala requirements-usb.txt e libusb")
        except (OSError, RuntimeError, ValueError) as error:
            self.finish_probe(f"Falha ao ler o SLABS · {error}")
        else:
            # The frames already reach the diagnostic trace through self.trace.
            readings = {key: value for key, value in result.items() if key != "frames"}
            message = "SLABS lido"
            with self.lock:
                self.slabs = {**readings, "source": "usb",
                              "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                try:
                    self.logbook.add_slabs(self.slabs, time.time())
                except OSError as error:
                    message = f"SLABS lido, mas a leitura não ficou guardada · {error}"
                if result.get("heights"):
                    self.heights.publish(result["heights"][-1])
            self.finish_probe(message)

    def monitor_heights(self, url):
        def publish(heights):
            with self.lock:
                self.heights.publish(heights)
                self.connection = "SLABS USB · alturas ao vivo"

        try:
            run_usb_operation(url, partial(watch_heights, stop=self.heights.stop, publish=publish),
                              report=self.trace)
        except ImportError:
            message = "Instala requirements-usb.txt e libusb"
        except (OSError, RuntimeError, ValueError) as error:
            message = f"Leitura das alturas SLABS interrompida · {error}"
        else:
            message = "Leitura das alturas SLABS terminada"
        with self.lock:
            self.heights.stop = None
        self.finish_probe(message)

    def monitor(self, url, stop):
        last_sample_tick = -1
        last_sample_time = None
        window = deque()
        window_distance = window_fuel = 0.0
        failures = 0

        def publish(values):
            nonlocal last_sample_tick, last_sample_time, window_distance, window_fuel, failures
            failures = 0
            if "injection" in values and "rpm" in values:
                fuel_lph = values["injection"] * values["rpm"] * 5 * 60 / (2 * 1e6 * DIESEL_KG_PER_L)
                values["fuel_lph"] = round(fuel_lph, 2)
                if values.get("speed", 0) > 0:
                    values["fuel_l100"] = round(100 * fuel_lph / values["speed"], 2)
            now = time.monotonic()
            elapsed = now - last_sample_time if last_sample_time is not None else 0
            last_sample_time = now
            if "fuel_lph" in values:
                if 0 < elapsed <= 5:
                    liters = fuel_lph * elapsed / 3600
                    distance = values.get("speed", 0) * elapsed / 3600
                    if distance > 0:
                        window.append((distance, liters))
                        window_distance += distance
                        window_fuel += liters
                        excess = window_distance - 80.4672
                        while excess > 0 and window:
                            km, fuel = window.popleft()
                            cut = min(km, excess)
                            removed = fuel * cut / km
                            window_distance -= cut
                            window_fuel -= removed
                            excess -= cut
                            if cut < km:
                                window.appendleft((km - cut, fuel - removed))
                if window_distance > 0:
                    values["rolling_l100"] = round(100 * window_fuel / window_distance, 2)
            with self.lock:
                self.trips.sample(values, time.time())
                values.update(self.trips.summary())
                self.live_sample = {"source": "usb", **values,
                                    "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                self.add_live(values, time.time())
                self.live_history.append(values)
                del self.live_history[:-60]
                self.reconnecting = False
                self.connection = "Motor USB · monitorização ativa"
                tick = int(time.monotonic())
                self.update_alerts(values, tick, last_sample_tick)
                last_sample_tick = tick
                if self.recording:
                    selected = set(self.preferences["log_fields"]) | {"time", "source"}
                    row = {key: value for key, value in self.live_sample.items() if key in selected}
                    try:
                        self.append(dict(row, alarms=" | ".join(self.app_alerts)))
                    except (OSError, ValueError) as error:
                        self.recording = False
                        self.detail.append(f"Falha ao gravar CSV · {error}")

        while not stop.is_set():
            try:
                try:
                    run_usb_operation(url, partial(engine_readings, stop=stop, publish=publish), report=self.trace)
                finally:
                    # The trip stays open, so that a short stop or a lost connection does not split it.
                    with self.lock:
                        self.trips.flush()
                        self.trips.revision += 1
                break
            except ImportError:
                self.finish_probe("Instala requirements-usb.txt e libusb")
                return
            except (OSError, RuntimeError, ValueError) as error:
                if last_sample_time is None:
                    # Nothing was ever read, so the cable or the ignition needs attention.
                    self.finish_probe(f"Monitorização interrompida · {error}")
                    return
                delay = RECONNECT_DELAYS[min(failures, len(RECONNECT_DELAYS) - 1)]
                failures += 1
                self.connection_lost(error, failures, stop)
                stop.wait(delay)
        self.finish_probe("Monitorização USB terminada")

    def connection_lost(self, error, attempt, stop):
        """Keep monitoring and recording switched on while the engine session is reopened."""
        with self.lock:
            if stop.is_set():
                return
            self.reconnecting = True
            self.connection = f"Ligação perdida · A religar (tentativa {attempt}) · {error}"
            self.detail.append(self.connection)
            del self.detail[:-120]
            # Limits cannot be checked without readings. Alerts that were active stay visible.
            lost = "Alerta da app · Ligação ao motor perdida · sem leituras novas"
            self.app_alerts = [lost, *(alert for alert in self.app_alerts if alert != lost)]

    def trace(self, line):
        with self.lock:
            self.detail.append(line)
            del self.detail[:-120]
            # The trace keeps only a few seconds of monitoring. The last problem of each block stays in the report.
            if match := PID_PROBLEM.fullmatch(line):
                self.diagnostic["pid_problems"] = {**self.diagnostic.get("pid_problems", {}), match[1]: match[2]}

    def finish_probe(self, message, *, keywords=None, coolant=None):
        with self.lock:
            self.connection = message
            self.diagnostic.update(
                result=message, completed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                keywords=keywords.hex(" ").upper() if keywords is not None else None,
            )
            if coolant is not None:
                self.live_sample = {"source": "usb", "coolant": coolant, "time": self.diagnostic["completed_at"]}
            self.busy = False
            self.reconnecting = False
            if self.monitor_stop is not None:
                self.recording = False
            self.monitor_stop = None

    def save_config(self, data):
        url = validated_usb_url(data.get("usb_url"))
        preferences = validated_preferences(data.get("preferences", self.preferences))
        self.write_config(url, preferences, self.ecu_drafts)
        self.usb_url = url
        self.preferences = preferences
        self.alert_since.clear()
        self.app_alerts.clear()

    def write_config(self, url, preferences, drafts):
        payload = {"usb_url": url, "preferences": preferences, "ecu_drafts": drafts,
                   "alert_defaults_applied": True}
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.config.parent,
                                delete=False) as handle:
            temporary = Path(handle.name)
            try:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.close()
                temporary.replace(self.config)
            finally:
                temporary.unlink(missing_ok=True)

    def action(self, name, data):
        with self.lock:
            if name == "stop_monitor":
                if self.monitor_stop is not None:
                    self.monitor_stop.set()
                    self.connection = "A terminar a monitorização USB"
            elif name == "stop_heights":
                if self.heights.stop is not None:
                    self.heights.stop.set()
                    self.connection = "A terminar a leitura das alturas"
            elif name == "calibrate_height":
                self.heights.add_measurement({side: data[f"{side}_mm"] for side in ("left", "right")
                                              if data.get(f"{side}_mm") is not None})
            elif name == "clear_height_calibration":
                self.heights.clear_calibration()
            elif name in ("usb", "read_usb", "monitor_usb", "read_engine_faults",
                          "read_engine_identity", "read_slabs", "monitor_heights"):
                phase = data.get("phase", FAULT_PHASES[0])
                if name == "read_engine_faults" and phase not in FAULT_PHASES:
                    raise ValueError("Fase de diagnóstico inválida.")
                if self.busy:
                    raise ValueError("Já existe um teste USB em curso.")
                self.mode = "offline"
                self.trip_active = False
                self.alert_since.clear()
                self.app_alerts.clear()
                self.history.clear()
                self.recording = False
                self.detail.clear()
                self.busy = True
                read = name == "read_usb"
                self.connection = "A ler a temperatura por USB" if read else "A testar o motor por USB"
                self.diagnostic = {"usb_url": self.usb_url, "result": self.connection}
                if name == "monitor_usb":
                    self.monitor_stop = Event()
                    self.live_history.clear()
                    self.new_series()
                    self.recording = self.preferences["auto_record"] == "yes"
                    self.connection = "A iniciar monitorização USB"
                    self.diagnostic["result"] = self.connection
                    Thread(target=self.monitor, args=(self.usb_url, self.monitor_stop), daemon=True).start()
                elif name == "read_engine_identity":
                    self.engine_identity = None
                    self.connection = "A ler identificação da ECU"
                    self.diagnostic["result"] = self.connection
                    Thread(target=self.read_identity, args=(self.usb_url,), daemon=True).start()
                elif name == "read_engine_faults":
                    self.engine_faults = None
                    self.connection = "A ler falhas do motor"
                    self.diagnostic["result"] = self.connection
                    Thread(target=self.read_faults, args=(self.usb_url, phase), daemon=True).start()
                elif name == "monitor_heights":
                    self.heights.start()
                    self.connection = "A iniciar a leitura das alturas"
                    self.diagnostic["result"] = self.connection
                    Thread(target=self.monitor_heights, args=(self.usb_url,), daemon=True).start()
                elif name == "read_slabs":
                    self.slabs = None
                    self.connection = "A ler o SLABS"
                    self.diagnostic["result"] = self.connection
                    Thread(target=self.read_slabs, args=(self.usb_url,), daemon=True).start()
                else:
                    Thread(target=self.probe, args=(self.usb_url,), kwargs={"read": read}, daemon=True).start()
            elif name == "config":
                if self.busy:
                    raise ValueError("Aguarda pelo fim do teste USB.")
                self.save_config(data)
            elif name == "ecu_draft":
                module = data.get("module")
                draft = validate_draft(module, data.get("values"))
                drafts = {**self.ecu_drafts, module: draft}
                self.write_config(self.usb_url, self.preferences, drafts)
                self.ecu_drafts = drafts
            elif name == "demo":
                if self.monitor_stop is not None:
                    raise ValueError("Termina a monitorização USB antes de iniciar a demonstração.")
                self.mode = "demo"
                self.trip_active = True
                self.alert_since.clear()
                self.app_alerts.clear()
                self.start = time.monotonic()
                self.trip_fuel = self.trip_distance = 0.0
                self.trip_seconds = self.idle_seconds = 0
                self.last_tick = -1
                self.history.clear()
                self.new_series()
            elif name == "offline":
                self.mode = "offline"
                self.trip_active = False
                self.recording = False
                self.history.clear()
            elif name == "record":
                if type(data.get("enabled")) is not bool:
                    raise ValueError("Estado de gravação inválido.")
                if data["enabled"] and self.mode != "demo" and self.monitor_stop is None:
                    raise ValueError("Inicia a monitorização USB ou a demonstração antes de gravar.")
                self.recording = data["enabled"]
            elif name == "trip":
                if type(data.get("enabled")) is not bool:
                    raise ValueError("Estado da viagem inválido.")
                if self.mode != "demo":
                    if self.trips.current is None:
                        raise ValueError("Não há uma viagem em curso.")
                    self.trips.close()
                    return
                self.trip_active = data["enabled"]
                self.last_tick = int(time.monotonic())
                if self.trip_active:
                    self.trip_fuel = self.trip_distance = 0.0
                    self.trip_seconds = self.idle_seconds = 0
                if self.history:
                    self.update_trip(self.history[-1])
            elif name == "odometer":
                self.trips.set_odometer(data.get("km"), time.time())
            elif name == "delete_trip":
                self.trips.delete(data.get("id"))
            elif name == "fillup":
                now = time.time()
                self.logbook.add_fillup({**data, "at": now if data.get("at") is None else data["at"]}, now)
            elif name == "add_service":
                self.logbook.add_service(data, time.time())
            elif name == "service_done":
                self.logbook.service_done(data, time.time())
            elif name == "delete_record":
                self.logbook.delete(data.get("kind"), data.get("id"))
            elif name == "save_usb_sample":
                if not self.live_sample:
                    raise ValueError("Ainda não há uma leitura USB para guardar.")
                self.append(self.live_sample)
            elif name == "note":
                note = data.get("note")
                if not isinstance(note, str) or not 0 < len(note.strip()) <= 500:
                    raise ValueError("Escreve uma nota com 1 a 500 caracteres.")
                note = note.strip()
                if note[0] in "=+-@":
                    note = "'" + note
                entry = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "note": note}
                self.append({"source": "note", **entry})
                self.notes = [*self.notes, entry][-50:]
                self.logbook.revision += 1
            elif name == "sls_fault":
                code = data.get("code")
                state = data.get("status")
                count = data.get("count")
                description = data.get("description", "")
                if not isinstance(code, str) or not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z .-]{0,23}", code.strip()):
                    raise ValueError("Introduz o código apresentado pelo equipamento.")
                if state not in ("Atual", "Intermitente", "Não indicado"):
                    raise ValueError("Estado da falha inválido.")
                if count is not None and (type(count) is not int or not 0 <= count <= 65535):
                    raise ValueError("Contagem de ocorrências inválida.")
                if not isinstance(description, str) or len(description) > 240:
                    raise ValueError("A descrição deve ter até 240 caracteres.")
                description = description.strip()
                if description.startswith(("=", "+", "-", "@")):
                    description = "'" + description
                fault = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                         "source": "slabs_manual", "fault_code": code.strip().upper(),
                         "fault_state": state, "fault_count": count, "fault_description": description}
                self.append(fault)
                self.sls_faults.append(fault)
                del self.sls_faults[:-50]
            elif name == "sls":
                readings = {}
                for field in ("left_v", "right_v", "left_height_mm", "right_height_mm"):
                    if data.get(field) in ("", None):
                        continue
                    value = float(data[field])
                    if field.endswith("_mm"):
                        if not 0 < value <= 1500:
                            raise ValueError("A altura deve ser superior a 0 e até 1500 mm.")
                    else:
                        sensor_supply_status(value)
                    readings[field] = value
                if type(data.get("sls")) is not bool:
                    raise ValueError("Estado da luz SLS inválido.")
                readings["sls"] = data["sls"]
                readings["time"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                self.append(dict(readings, source="manual"))
                self.manual = readings
            else:
                raise ValueError("Ação desconhecida.")

    def sample(self):
        now = time.monotonic()
        tick = int(now)
        if tick == self.last_tick:
            return
        previous_tick = self.last_tick
        self.last_tick = tick
        if self.mode != "demo":
            return
        elapsed = int(now - self.start)
        row = {
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "demo", "coolant": round(89 + 7 * sin(elapsed / 13), 1),
            "rpm": round(1100 + 320 * sin(elapsed / 4)),
            "battery": round(14.1 + 0.21 * sin(elapsed / 8), 2),
            "boost": round(0.35 + 0.22 * sin(elapsed / 5), 2),
            "speed": 0 if elapsed % 45 < 6 else round(42 + 18 * sin(elapsed / 7)),
            "inlet_temp": round(26 + 3 * sin(elapsed / 17), 1),
            "fuel_temp": round(37 + 2 * sin(elapsed / 25), 1),
            "ambient_temp": 18.5, "throttle": round(24 + 13 * sin(elapsed / 5)),
            "left_height": 118, "right_height": 102, "compressor_v": 0.1,
            "left_valve_v": 0.0, "right_valve_v": 0.1, "exhaust_valve_v": 0.0,
            "left_v": 5.02, "right_v": 4.55, "sls": True,
        }
        row["ambient_pressure"] = 1.01
        row["map"] = round(row["boost"] + row["ambient_pressure"], 2)
        row["maf"] = round(65 + 18 * sin(elapsed / 4), 1)
        row["injection"] = round(8.5 + 3 * sin(elapsed / 4), 2)
        fuel_lph = row["injection"] * row["rpm"] * 5 * 60 / (2 * 1e6 * DIESEL_KG_PER_L)
        row["fuel_lph"] = round(fuel_lph, 2)
        row["fuel_l100"] = round(100 * fuel_lph / row["speed"], 2) if row["speed"] else None
        if self.trip_active and 0 < tick - previous_tick <= 3:
            seconds = tick - previous_tick
            hours = seconds / 3600
            self.trip_seconds += seconds
            if row["speed"] == 0 and row["rpm"] > 0:
                self.idle_seconds += seconds
            self.trip_fuel += fuel_lph * hours
            self.trip_distance += row["speed"] * hours
        self.update_trip(row)
        self.update_alerts(row, tick, previous_tick)
        self.add_live(row, time.time())
        self.history.append(row)
        del self.history[:-60]
        if self.recording:
            selected = set(self.preferences["log_fields"]) | {"time", "source"}
            recorded = {key: value for key, value in row.items() if key in selected}
            self.append(dict(recorded, alarms=" | ".join(sls_alarms(row) + self.app_alerts)))

    def update_trip(self, row):
        row["trip_l100"] = round(100 * self.trip_fuel / self.trip_distance, 2) if self.trip_distance else None
        row.update(
            trip_km=round(self.trip_distance, 3),
            trip_liters=round(self.trip_fuel, 4),
            trip_minutes=round(self.trip_seconds / 60, 2),
            idle_minutes=round(self.idle_seconds / 60, 2),
            trip_speed=round(3600 * self.trip_distance / self.trip_seconds, 1) if self.trip_seconds else None,
        )
    def update_alerts(self, row, tick, previous_tick):
        if tick - previous_tick > MAX_SAMPLE_GAP:
            self.alert_since.clear()
        self.app_alerts = []
        for setting, field, label, direction in ALERT_RULES:
            limit = self.preferences[setting]
            idle = setting == "charging_min" and row.get("rpm", 0) < RUNNING_RPM
            if limit is None or idle or field not in row or (row[field] - limit) * direction <= 0:
                self.alert_since.pop(setting, None)
                continue
            since = self.alert_since.setdefault(setting, tick)
            if tick - since >= self.preferences["alert_seconds"]:
                self.app_alerts.append(f"Alerta da app · {label}")

    def upgrade_log(self):
        if not self.log.is_file() or not self.log.stat().st_size:
            return
        with self.log.open(encoding="utf-8", newline="") as source:
            rows = csv.DictReader(source)
            if rows.fieldnames == list(FIELDS):
                return
            if not set(rows.fieldnames or ()).issubset(FIELDS):
                raise ValueError("O CSV existente tem colunas desconhecidas.")
            with NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
                                    dir=self.log.parent, delete=False) as target:
                temporary = Path(target.name)
                try:
                    writer = csv.DictWriter(target, fieldnames=FIELDS)
                    writer.writeheader()
                    writer.writerows(rows)
                    target.close()
                    temporary.replace(self.log)
                finally:
                    temporary.unlink(missing_ok=True)

    def append(self, row):
        self.upgrade_log()
        row = dict(row)
        row.setdefault("alarms", " | ".join(sls_alarms(row)))
        with self.log.open("a+", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            if not handle.tell():
                writer.writeheader()
            writer.writerow(row)

    def state(self):
        with self.lock:
            try:
                self.sample()
            except (OSError, ValueError) as error:
                self.recording = False
                self.connection = f"Falha ao gravar · {error}"
            row = dict(self.history[-1]) if self.history else {}
            correction = self.fuel_correction()
            reminders = self.service_reminders()
            return {"mode": self.mode, "connection": self.connection, "busy": self.busy,
                    "usb_url": self.usb_url, "diagnostic": self.diagnostic.copy(),
                    "engine_faults": self.engine_faults, "engine_identity": self.engine_identity,
                    "slabs": self.slabs, "heights": self.heights.state(),
                    "engine_fault_history": self.engine_fault_history[:],
                    "preferences": self.preferences.copy(), "trip_active": self.trip_active,
                    "trip_open": self.trips.current is not None,
                    "trip_id": self.trips.current["id"] if self.trips.current else None,
                    "trip_last_at": self.trips.current["last_at"] if self.trips.current else None,
                    "trip_revision": self.trips.revision, "trip_error": self.trips.error,
                    "odometer": self.trips.odometer(), "logbook_revision": self.logbook.revision,
                    "fuel_correction": correction, "service_reminders": reminders,
                    "log_fields": LOG_FIELDS,
                    "recording": self.recording, "detail": self.detail[:], "row": row,
                    "live_sample": corrected(self.live_sample, correction),
                    "injector_history": [
                        [sample[field] for field in CYLINDER_FIELDS]
                        for sample in self.live_history
                        if all(sample.get(field) is not None for field in CYLINDER_FIELDS)
                    ],
                    "monitoring": self.monitor_stop is not None,
                    "reconnecting": self.reconnecting,
                    "app_alerts": self.app_alerts[:] if self.mode == "demo" or self.monitor_stop is not None else [],
                    "monitor_stopping": bool(self.monitor_stop and self.monitor_stop.is_set()),
                    "manual": self.manual.copy(), "sls_faults": self.sls_faults[:], "alarms": (sls_alarms(row) + self.app_alerts if self.mode == "demo"
                               else sls_alarms(self.manual) + (self.app_alerts if self.monitor_stop is not None else []))}

    def ecu_configuration(self):
        with self.lock:
            return {"modules": MODULES, "drafts": self.ecu_drafts.copy(), "source": "local_draft"}

    def export(self):
        with self.lock:
            if self.log.exists():
                return self.log.read_bytes()
        buffer = io.StringIO()
        csv.DictWriter(buffer, fieldnames=FIELDS).writeheader()
        return buffer.getvalue().encode()

    def trip_history(self):
        with self.lock:
            correction = self.fuel_correction()
            return [scaled(trip, correction, "liters", "l100") for trip in self.trips.trips()]

    def trip_points(self, trip_id):
        with self.lock:
            correction = self.fuel_correction()
            return [scaled(point, correction, "fuel_lph") for point in self.trips.points(trip_id)]

    def export_trips(self):
        with self.lock:
            return self.trips.export(self.fuel_correction())

    def export_fillups(self):
        with self.lock:
            return self.logbook.export_fillups()

    def export_slabs(self):
        with self.lock:
            return json.dumps(self.logbook.slabs_readings(), ensure_ascii=False, indent=2).encode()


def scaled(row, correction, *fields):
    """Return the row with the correction applied to its fuel fields."""
    if not correction:
        return row
    return {**row, **{field: round(row[field] * correction["factor"], 4)
                      for field in fields if row.get(field) is not None}}


def validated_preferences(values):
    if not isinstance(values, dict):
        raise ValueError("Preferências inválidas.")
    prefs = {**DEFAULT_PREFS, **{key: values[key] for key in DEFAULT_PREFS if key in values}}
    choices = {
        "theme": ("night", "day"), "temperature": ("C", "F"), "pressure": ("bar", "kPa"),
        "chart": PANEL_FIELDS, "gearbox": ("unknown", "manual", "automatic"),
        "sls": ("unknown", "yes", "no"), "ace": ("unknown", "yes", "no"),
        "auto_record": ("yes", "no"), "alert_sound": ("yes", "no"),
    }
    for key, allowed in choices.items():
        if prefs[key] not in allowed:
            raise ValueError(f"Opção inválida: {key}.")
    for key, allowed in (("cards", PANEL_FIELDS), ("log_fields", LOG_FIELDS)):
        items = prefs[key]
        if not isinstance(items, list) or any(item not in allowed for item in items):
            raise ValueError(f"Seleção inválida: {key}.")
        prefs[key] = [item for item in allowed if item in items]
    year = prefs["year"]
    if not isinstance(year, str) or (year and not re.fullmatch(r"\d{4}", year)):
        raise ValueError("Introduz o ano com quatro algarismos.")
    for key in ALERT_LIMITS + GAUGE_LIMITS:
        value = prefs[key]
        if value is not None and (type(value) not in (int, float) or not isfinite(value)):
            raise ValueError("Limite de aviso inválido.")
    expected = prefs["expected_faults"]
    if not isinstance(expected, str) or len(expected) > 300:
        raise ValueError("Falhas esperadas inválidas.")
    codes = expected.replace(",", " ").split()
    if any(not FAULT_CODE.fullmatch(code) for code in codes):
        raise ValueError("Indica as falhas esperadas no formato 01-7, separadas por espaços.")
    prefs["expected_faults"] = " ".join(sorted(set(codes)))
    seconds = prefs["alert_seconds"]
    if type(seconds) is not int or not 0 <= seconds <= 300:
        raise ValueError("A duração mínima deve estar entre 0 e 300 segundos.")
    return prefs


def validated_usb_url(value):
    if not isinstance(value, str):
        raise ValueError("Introduz um URL FTDI válido.")
    value = value.strip()
    if len(value) > 200 or not re.fullmatch(r"ftdi://[a-zA-Z0-9_.:-]*/[1-9][0-9]*", value):
        raise ValueError("Usa um URL FTDI como ftdi://ftdi:232/1.")
    return value


def sls_alarms(row):
    alarms = ["Luz SLS acesa"] if row.get("sls") else []
    for field, side in (("left_v", "esquerdo"), ("right_v", "direito")):
        if field in row and (status := sensor_supply_status(row[field])) != "dentro da referência":
            alarms.append(f"Sensor {side} · alimentação {status}")
    return alarms


def handler_for(dashboard):
    class Handler(BaseHTTPRequestHandler):
        def send_data(self, status, content, data, *, attachment=None):
            self.send_response(status)
            self.send_header("Content-Type", f"{content}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if attachment:
                self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
            self.end_headers()
            self.wfile.write(data)

        def json_response(self, status, payload):
            self.send_data(status, "application/json", json.dumps(payload).encode())

        def valid_host(self):
            host = self.headers.get("Host", "")
            if host.partition(":")[0] in ("127.0.0.1", "localhost"):
                return True
            self.send_error(403)
            return False

        def do_GET(self):
            if not self.valid_host():
                return
            if self.path == "/api/state":
                self.json_response(200, dashboard.state())
            elif self.path == "/api/ecu-config":
                self.json_response(200, dashboard.ecu_configuration())
            elif self.path == "/api/log.csv":
                self.send_data(200, "text/csv", dashboard.export(), attachment="td5-registos.csv")
            elif match := LIVE_REQUEST.fullmatch(self.path):
                self.json_response(200, dashboard.live_series(match[1], int(match[2] or 0)))
            elif self.path in ("/api/logbook", "/api/fillups.csv", "/api/slabs.json"):
                self.send_logbook()
            elif self.path == "/api/trips" or self.path == "/api/trips.csv" or TRIP_POINTS.fullmatch(self.path):
                self.send_trips()
            elif self.path in ASSETS:
                name, content = ASSETS[self.path]
                self.send_data(200, content, (WEB / name).read_bytes())
            else:
                self.send_error(404)

        def send_trips(self):
            try:
                if self.path == "/api/trips.csv":
                    self.send_data(200, "text/csv", dashboard.export_trips(), attachment="td5-viagens.csv")
                elif self.path == "/api/trips":
                    self.json_response(200, {"trips": dashboard.trip_history()})
                else:
                    trip_id = int(TRIP_POINTS.fullmatch(self.path)[1])
                    self.json_response(200, {"points": dashboard.trip_points(trip_id)})
            except OSError as error:
                self.json_response(500, {"error": str(error)})

        def send_logbook(self):
            try:
                if self.path == "/api/logbook":
                    self.json_response(200, dashboard.logbook_lists())
                elif self.path == "/api/fillups.csv":
                    self.send_data(200, "text/csv", dashboard.export_fillups(), attachment="td5-abastecimentos.csv")
                else:
                    self.send_data(200, "application/json", dashboard.export_slabs(),
                                   attachment="td5-slabs-historico.json")
            except OSError as error:
                self.json_response(500, {"error": str(error)})

        def do_POST(self):
            if not self.valid_host():
                return
            if self.path != "/api/action":
                self.send_error(404)
                return
            if self.headers.get_content_type() != "application/json":
                self.send_error(415)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4096:
                    raise ValueError("Pedido inválido.")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("Pedido inválido.")
                if data["action"] == "decode":
                    capture = bytes.fromhex(data["frame"])
                    self.json_response(200, {"coolant": decode_coolant(capture)})
                    return
                dashboard.action(data["action"], data)
            except (KeyError, TypeError, ValueError) as error:
                self.json_response(400, {"error": str(error)})
            except OSError as error:
                self.json_response(500, {"error": f"Falha ao gravar · {error}"})
            else:
                self.json_response(200, dashboard.state())

        def log_message(self, *_args):
            pass

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--log", type=Path, default=Path("td5-registos.csv"))
    parser.add_argument("--config", type=Path, help="Override the local settings file")
    args = parser.parse_args()
    try:
        dashboard = Dashboard(args.log, args.config)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(f"Falha ao carregar configuração ou registos · {error}")
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(dashboard)) as server:
        print(f"Dashboard: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
