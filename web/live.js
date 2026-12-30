// Live charts with up to 15 minutes of samples. Loaded after app.js and chart.js.
let liveSeries = "0";
let liveSamples = [];   // {time, coolant, rpm, ...}, with time in milliseconds
let livePointer = null;
let liveLoading = false;

const LIVE_KEEP_MS = 15 * 60000;
const LIVE_GAP_MS = 10000;
// Smallest range of each chart, so that sensor noise does not look like a real change.
const liveRange = {coolant: 6, rpm: 300, battery: 0.6, boost: 0.3, speed: 15, fuel_lph: 1.5};
const liveUnit = field => ({coolant: `°${currentPrefs.temperature ?? "C"}`, rpm: "rpm", battery: "V",
                            boost: currentPrefs.pressure ?? "bar", speed: "km/h", maf: "kg/h", fuel_lph: "L/h"})[field];
const liveNumber = (field, value) => value.toLocaleString("pt-PT",
  {minimumFractionDigits: formats[field], maximumFractionDigits: formats[field]});

async function loadLive() {
  if (liveLoading) return;
  liveLoading = true;
  try {
    const response = await fetch(`/api/live?series=${liveSeries}&after=${liveSamples.at(-1)?.time ?? 0}`);
    if (!response.ok) return;
    const {series, fields, samples} = await response.json();
    if (series !== liveSeries) liveSamples = [];
    liveSeries = series;
    liveSamples.push(...samples.map(row => Object.fromEntries(fields.map((field, index) => [field, row[index]]))));
    const oldest = (liveSamples.at(-1)?.time ?? 0) - LIVE_KEEP_MS;
    liveSamples = liveSamples.filter(sample => sample.time >= oldest);
    drawLive();
  } catch {
    // app.js already reports a lost server.
  } finally {
    liveLoading = false;
  }
}

function drawLive() {
  drawLiveChart();
  drawScatter(el("maf-rpm"), "maf");
  drawScatter(el("boost-rpm"), "boost");
}

function drawLiveChart() {
  const canvas = el("trend");
  if (!canvas.clientWidth) return;   // hidden tab
  const field = el("trend-field").value;
  const minutes = Number(el("trend-window").value);
  const to = liveSamples.at(-1)?.time ?? 0;
  const from = to - minutes * 60000;
  const points = liveSamples.filter(sample => sample.time >= from && sample[field] != null)
    .map(sample => ({x: sample.time, y: displayedValue(field, sample[field])}));
  const values = points.map(point => point.y);
  const name = el("trend-field").selectedOptions[0].textContent;
  canvas.hidden = !points.length;
  el("trend-empty").hidden = points.length > 0;
  el("trend-summary").textContent = "";
  if (!points.length) return;
  const low = Math.min(...values), high = Math.max(...values);
  const scale = field === "coolant" && currentPrefs.temperature === "F" ? 1.8
    : field === "boost" && currentPrefs.pressure === "kPa" ? 100 : 1;
  const hovered = livePointer && pointAt(livePointer, points, from, to);
  const unit = liveUnit(field);
  el("trend-summary").textContent = hovered
    ? `${liveNumber(field, hovered.y)} ${unit} às ${new Date(hovered.x).toLocaleTimeString("pt-PT")}`
    : `mínimo ${liveNumber(field, low)} · máximo ${liveNumber(field, high)} ${unit}`;
  canvas.setAttribute("aria-label", `${name}, últimos ${minutes} minutos. ${el("trend-summary").textContent}`);
  drawTimeChart(canvas, points, {
    from, to, gap: LIVE_GAP_MS, hovered, ticks: niceTicks(low, high, liveRange[field] * scale),
    xLabels: [{x: from, text: `há ${minutes} min`},
              {x: (from + to) / 2, text: `há ${(minutes / 2).toLocaleString("pt-PT")} min`},
              {x: to, text: "última leitura"}]
  });
}

// One dot per sample. The axis texts below the chart give the range of each axis.
function drawScatter(canvas, field) {
  if (!canvas.clientWidth) return;
  const {ctx, width, height} = prepareCanvas(canvas);
  const samples = liveSamples.filter(sample => sample[field] != null && sample.rpm != null);
  const [yText, xText] = canvas.nextElementSibling.children;
  yText.textContent = `↑ ${liveUnit(field)}`;
  xText.textContent = "rpm →";
  ctx.strokeStyle = chartColor("--line");
  ctx.strokeRect(0.5, 0.5, width - 1, height - 1);
  if (!samples.length) return;
  const range = (values, smallest) => {
    const low = Math.min(...values);
    return [low, Math.max(smallest, Math.max(...values) - low)];
  };
  const ys = samples.map(sample => displayedValue(field, sample[field]));
  const [xLow, xRange] = range(samples.map(sample => sample.rpm), 1);
  const [yLow, yRange] = range(ys, 0.01);
  yText.textContent = `↑ ${liveNumber(field, yLow)} a ${liveNumber(field, yLow + yRange)} ${liveUnit(field)}`;
  xText.textContent = `${liveNumber("rpm", xLow)} a ${liveNumber("rpm", xLow + xRange)} rpm →`;
  ctx.fillStyle = chartColor("--green");
  samples.forEach((sample, index) => {
    ctx.fillRect(6 + (width - 16) * (sample.rpm - xLow) / xRange,
                 height - 10 - (height - 16) * (ys[index] - yLow) / yRange, 4, 4);
  });
}

el("trend").addEventListener("pointermove", event => {
  livePointer = {offsetX: event.offsetX, target: event.target};
  drawLiveChart();
});
el("trend").addEventListener("pointerleave", () => {
  livePointer = null;
  drawLiveChart();
});
for (const id of ["trend-field", "trend-window"]) el(id).addEventListener("change", drawLiveChart);
for (const tab of tabs) tab.addEventListener("click", drawLive);
addEventListener("resize", drawLive);
document.addEventListener("td5-state", loadLive);
