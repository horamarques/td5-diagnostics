// Driving view. It shows a value only while it is fresh, because an old number looks like a real one.
const driveEl = id => document.getElementById(id);
const STALE_MS = 10000;
const number = (value, digits) => value == null ? "—"
  : value.toLocaleString("pt-PT", {minimumFractionDigits: digits, maximumFractionDigits: digits});
let sampleTime = null;
let sampleSeen = 0;
let monitoring = false;
let loading = false;

function freshValues(state) {
  if (state.mode === "demo") return state.row;
  const time = state.live_sample?.time;
  if (time !== sampleTime) {
    sampleTime = time;
    sampleSeen = performance.now();
  }
  const fresh = state.monitoring && !state.reconnecting && time && performance.now() - sampleSeen < STALE_MS;
  return fresh ? state.live_sample : {};
}

function show(state) {
  const prefs = state.preferences;
  const values = freshValues(state);
  document.documentElement.dataset.theme = prefs.theme;
  const fahrenheit = prefs.temperature === "F", kpa = prefs.pressure === "kPa";
  const shown = {
    speed: number(values.speed, 0),
    coolant: number(values.coolant == null ? null : fahrenheit ? values.coolant * 1.8 + 32 : values.coolant, 0),
    boost: number(values.boost == null ? null : kpa ? values.boost * 100 : values.boost, kpa ? 0 : 2)
  };
  for (const output of document.querySelectorAll("[data-drive]")) output.textContent = shown[output.dataset.drive];
  document.querySelector("[data-unit=temperature]").textContent = fahrenheit ? "°F" : "°C";
  document.querySelector("[data-unit=pressure]").textContent = prefs.pressure;
  const over = (value, limit) => value != null && limit != null && value > limit;
  driveEl("drive-coolant").classList.toggle("over", over(values.coolant, prefs.coolant_max));
  driveEl("drive-boost").classList.toggle("over", over(values.boost, prefs.boost_max));
  // Litres per 100 km mean nothing while the car is stopped.
  const moving = values.speed > 0;
  driveEl("drive-fuel").textContent = number(moving ? values.fuel_l100 : values.fuel_lph, 1);
  driveEl("drive-fuel-unit").textContent = moving || values.fuel_lph == null ? "L/100 km" : "L/h";
  driveEl("drive-trip").textContent = [
    values.trip_km == null ? null : `Viagem ${number(values.trip_km, 1)} km`,
    values.trip_l100 == null ? null : `média ${number(values.trip_l100, 1)} L/100 km`,
    values.trip_minutes == null ? null : `${number(values.trip_minutes, 0)} min`,
    values.battery == null ? null : `${number(values.battery, 1)} V`
  ].filter(Boolean).join(" · ");
  driveEl("drive-reminder").hidden = !state.service_reminders.length;
  driveEl("drive-reminder").textContent = state.service_reminders.map(({name, remaining_km: left}) =>
    `${name}: ${left < 0 ? "passou" : "faltam"} ${number(Math.abs(left), 0)} km`).join(" · ");
  driveEl("drive-status").textContent = state.mode === "demo" ? "DEMONSTRAÇÃO · DADOS SIMULADOS" : state.connection;
  monitoring = state.monitoring;
  driveEl("drive-monitor").hidden = state.mode === "demo";
  driveEl("drive-monitor").disabled = state.monitor_stopping || (state.busy && !monitoring);
  driveEl("drive-monitor").textContent = monitoring ? "Terminar" : "Iniciar monitorização";
  driveEl("drive-monitor").classList.toggle("secondary", monitoring);
  renderAlerts(state);
}

async function update() {
  if (loading) return;
  loading = true;
  try {
    const response = await fetch("/api/state");
    if (!response.ok) throw Error();
    show(await response.json());
  } catch {
    for (const output of document.querySelectorAll("output")) output.textContent = "—";
    driveEl("drive-trip").textContent = "";
    driveEl("drive-status").textContent = "Ligação ao servidor interrompida";
    driveEl("drive-monitor").disabled = true;
  } finally {
    loading = false;
  }
}

driveEl("drive-monitor").onclick = async () => {
  try {
    const response = await fetch("/api/action", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({action: monitoring ? "stop_monitor" : "monitor_usb"})
    });
    const state = await response.json();
    if (!response.ok) throw Error(state.error);
    show(state);
  } catch (error) {
    driveEl("drive-status").textContent = error.message;
  }
};

update();
setInterval(update, 1000);
