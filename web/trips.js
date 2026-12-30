// Trip history and total kilometres. Loaded after app.js, which provides el, action and showError.
let tripState = {};
let tripRevision = null;
let tripList = [];
let openTrip = null;
let tripPoints = [];

const TRIP_PAUSE_MS = 600000;
const tripNumber = (value, digits) => value == null ? "—"
  : value.toLocaleString("pt-PT", {minimumFractionDigits: digits, maximumFractionDigits: digits});
const tripDate = seconds => new Date(seconds * 1000).toLocaleString("pt-PT", {dateStyle: "short", timeStyle: "short"});
const tripDuration = seconds => {
  const minutes = Math.round(seconds / 60);
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")}`;
};
// The trip in progress is shown in the cards above, so it only joins the list when monitoring ends.
const listedTrips = () => tripList.filter(trip => !(tripState.monitoring && trip.id === tripState.trip_id));

function renderOdometer(odometer) {
  el("odometer").textContent = odometer ? tripNumber(odometer.km, 0) : "—";
  el("odometer-status").textContent = odometer
    ? [`Acertado em ${tripDate(odometer.set_at)} com ${tripNumber(odometer.set_km, 0)} km`,
       `${tripNumber(odometer.added, 1)} km registados desde então`,
       odometer.difference == null ? null
         : `diferença no último acerto: ${odometer.difference > 0 ? "+" : ""}${tripNumber(odometer.difference, 1)} km`]
      .filter(Boolean).join(" · ")
    : "Introduz uma vez os quilómetros do quadrante. A app soma os quilómetros de cada viagem.";
}

function renderTripControls(state) {
  if (state.mode === "demo") return;
  const recent = state.trip_open && Date.now() - state.trip_last_at * 1000 < TRIP_PAUSE_MS;
  el("trip-toggle").disabled = !recent;
  el("trip-toggle").dataset.active = "true";
  el("trip-toggle").textContent = state.monitoring ? "Começar nova viagem" : "Terminar viagem";
  el("trip-status").textContent = !recent
    ? state.monitoring ? "A viagem começa quando o motor estiver a trabalhar." : "Sem viagem em curso"
    : state.monitoring ? "Viagem em curso · guardada automaticamente"
    : "Em pausa · continua se a monitorização voltar em menos de 10 minutos";
}

function renderTripList() {
  const trips = listedTrips();
  el("trip-empty").hidden = trips.length > 0;
  el("trip-table").hidden = !trips.length;
  el("trip-rows").replaceChildren(...trips.map(trip => {
    const row = document.createElement("tr");
    const cells = [tripDate(trip.started_at), tripDuration(trip.seconds), tripNumber(trip.km, 1),
                   tripNumber(trip.average_speed, 0), tripNumber(trip.max_speed, 0),
                   tripNumber(trip.liters, 1), tripNumber(trip.l100, 1)];
    row.append(...cells.map(text => {
      const cell = document.createElement("td");
      cell.textContent = text;
      return cell;
    }));
    const actions = document.createElement("td");
    for (const [text, run] of [["Ver", () => showTrip(trip)], ["Apagar", () => deleteTrip(trip)]]) {
      const button = document.createElement("button");
      button.className = "secondary";
      button.textContent = text;
      button.setAttribute("aria-label", `${text} a viagem de ${tripDate(trip.started_at)}`);
      button.onclick = run;
      actions.append(button);
    }
    row.append(actions);
    return row;
  }));
  if (openTrip && !trips.some(trip => trip.id === openTrip.id)) {
    openTrip = null;
    el("trip-detail").hidden = true;
  }
}

async function tripRequest(path) {
  const response = await fetch(path);
  const data = await response.json();
  if (!response.ok) throw Error(data.error);
  return data;
}

async function loadTrips(revision) {
  tripRevision = revision;
  try {
    tripList = (await tripRequest("/api/trips")).trips;
    renderTripList();
  } catch (error) {
    el("trip-error").textContent = error.message;
    el("trip-error").hidden = false;
  }
}

async function showTrip(trip) {
  try {
    tripPoints = (await tripRequest(`/api/trips/${trip.id}`)).points;
  } catch (error) {
    showError(error.message);
    return;
  }
  openTrip = trip;
  el("trip-detail").hidden = false;
  el("trip-detail-title").textContent = `Viagem de ${tripDate(trip.started_at)}`;
  el("trip-detail-notes").textContent = [
    `${tripDuration(trip.idle_seconds)} ao ralenti`,
    trip.estimated_km >= 0.05 ? `inclui ${tripNumber(trip.estimated_km, 1)} km estimados em falhas curtas de leitura` : null,
    trip.missing_seconds >= 1
      ? `${tripDuration(Math.max(60, trip.missing_seconds))} sem leitura da velocidade, por isso a distância real é maior` : null
  ].filter(Boolean).join(" · ");
  drawTripCharts();
  el("trip-detail").scrollIntoView({block: "nearest"});
}

async function deleteTrip(trip) {
  if (!confirm(`Apagar a viagem de ${tripDate(trip.started_at)}? Os quilómetros continuam no total.`)) return;
  try {
    await action("delete_trip", {id: trip.id});
  } catch (error) {
    showError(error.message);
  }
}

function drawTripChart(canvas, field, digits, hovered) {
  const scale = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  const style = getComputedStyle(document.documentElement);
  const color = name => style.getPropertyValue(name).trim();
  const known = tripPoints.filter(point => point[field] != null);
  const highest = Math.max(0, ...known.map(point => point[field]));
  const unit = [5, 10, 15, 20, 30, 50, 75, 100, 150].find(step => step * 2 >= highest) ?? Math.ceil(highest / 2);
  const last = Math.max(tripPoints.at(-1)?.minute ?? 0, 0.1);
  const left = 40, right = 12, top = 10, bottom = 22;
  const x = minute => left + (width - left - right) * minute / last;
  const y = value => height - bottom - (height - top - bottom) * value / (unit * 2);
  ctx.font = "12px sans-serif";
  ctx.lineWidth = 1;
  ctx.strokeStyle = color("--line");
  ctx.fillStyle = color("--muted");
  ctx.textAlign = "right";
  for (const value of [0, unit, unit * 2]) {
    ctx.beginPath();
    ctx.moveTo(left, y(value));
    ctx.lineTo(width - right, y(value));
    ctx.stroke();
    ctx.fillText(String(value), left - 6, y(value) + 4);
  }
  ctx.textAlign = "left";
  ctx.fillText("0 min", left, height - 5);
  ctx.textAlign = "right";
  ctx.fillText(`${tripNumber(last, last < 10 ? 1 : 0)} min`, width - right, height - 5);
  ctx.strokeStyle = color("--green");
  ctx.lineWidth = 2;
  ctx.lineJoin = "round";
  ctx.beginPath();
  let previous = null;
  for (const point of tripPoints) {
    if (point[field] == null) continue;
    // A pause or lost connection leaves a gap in the line.
    if (previous && point.minute - previous.minute <= 1.1) ctx.lineTo(x(point.minute), y(point[field]));
    else ctx.moveTo(x(point.minute), y(point[field]));
    previous = point;
  }
  ctx.stroke();
  const readout = canvas.parentElement.querySelector("figcaption span");
  readout.textContent = "";
  if (hovered?.[field] == null) return;
  ctx.strokeStyle = color("--muted");
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(x(hovered.minute), top);
  ctx.lineTo(x(hovered.minute), height - bottom);
  ctx.stroke();
  ctx.fillStyle = color("--green");
  ctx.strokeStyle = color("--panel");
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(x(hovered.minute), y(hovered[field]), 5, 0, 2 * Math.PI);
  ctx.fill();
  ctx.stroke();
  readout.textContent = ` · ${tripNumber(hovered[field], digits)} aos ${tripNumber(hovered.minute, 1)} min`;
}

function drawTripCharts(hovered) {
  if (!openTrip || el("journey").hidden) return;
  drawTripChart(el("trip-speed-chart"), "speed", 0, hovered);
  drawTripChart(el("trip-fuel-chart"), "fuel_lph", 1, hovered);
}

for (const canvas of [el("trip-speed-chart"), el("trip-fuel-chart")]) {
  canvas.addEventListener("pointermove", event => {
    if (!tripPoints.length) return;
    const share = (event.offsetX - 40) / (canvas.clientWidth - 52);
    const minute = share * tripPoints.at(-1).minute;
    drawTripCharts(tripPoints.reduce((best, point) =>
      Math.abs(point.minute - minute) < Math.abs(best.minute - minute) ? point : best));
  });
  canvas.addEventListener("pointerleave", () => drawTripCharts());
}
addEventListener("resize", () => drawTripCharts());
el("tab-journey").addEventListener("click", () => drawTripCharts());

document.addEventListener("td5-state", event => {
  tripState = event.detail;
  renderOdometer(tripState.odometer);
  renderTripControls(tripState);
  el("trip-error").textContent = tripState.trip_error ? `${tripState.trip_error}. As viagens podem não estar a ser guardadas.` : "";
  el("trip-error").hidden = !tripState.trip_error;
  if (tripState.trip_revision !== tripRevision) loadTrips(tripState.trip_revision);
});

el("odometer-form").onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    await action("odometer", {km: Number(new FormData(form).get("km"))});
    form.reset();
    el("odometer-result").textContent = "Total guardado.";
  } catch (error) {
    el("odometer-result").textContent = error.message;
  }
};
