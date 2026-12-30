// Dials with a red line, on the articles that have data-gauge. Loaded before app.js, which calls renderGauges.
const SVG = "http://www.w3.org/2000/svg";
const START = -110, SWEEP = 220;   // degrees, 0 is up

// Scale of each dial in the units of the ECU: °C, bar, V. "near" is the width of the amber zone.
const gaugeScales = {
  coolant: {min: 40, max: 130, near: 5}, rpm: {min: 0, max: 5500, near: 650},
  battery: {min: 10, max: 16}, boost: {min: 0, max: 1.6, near: 0.1},
  speed: {min: 0, max: 160}, map: {min: 0.6, max: 2.6, near: 0.1}, throttle: {min: 0, max: 100},
  inlet_temp: {min: -10, max: 110, near: 15}, fuel_temp: {min: -10, max: 110, near: 20},
  ambient_temp: {min: -10, max: 50}, maf: {min: 0, max: 600},
  ambient_pressure: {min: 0.6, max: 1.1}, injection: {min: 0, max: 60}
};

// Red line of one reading. The coolant, battery and boost use the limits of the app alerts,
// so a dial and an alert never disagree. side is 1 when the red zone is above the limit.
function gaugeLimit(key, readings, prefs) {
  const above = limit => limit == null ? null : {limit, side: 1};
  if (key === "battery") {
    const running = readings.rpm >= 600;   // RUNNING_RPM in dashboard.py
    const limits = [prefs.battery_min, running ? prefs.charging_min : null].filter(value => value != null);
    return limits.length ? {limit: Math.max(...limits), side: -1} : null;
  }
  // The absolute pressure is the boost plus the atmosphere.
  if (key === "map") return above(prefs.boost_max == null ? null : prefs.boost_max + (readings.ambient_pressure ?? 1.013));
  return above(prefs[`${key}_max`]);
}

function gaugeState(key, value, line) {
  if (value == null || !line) return "";
  if ((value - line.limit) * line.side > 0) return "red";
  const near = gaugeScales[key].near;
  return near && value > line.limit - near ? "near" : "";
}

function arc(from, to, radius) {
  const point = angle => {
    const radians = angle * Math.PI / 180;
    return `${(100 + radius * Math.sin(radians)).toFixed(2)} ${(100 - radius * Math.cos(radians)).toFixed(2)}`;
  };
  return `M${point(from)}A${radius} ${radius} 0 ${to - from > 180 ? 1 : 0} 1 ${point(to)}`;
}

function buildGauge(article) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 200 146");
  svg.setAttribute("aria-hidden", "true");   // the number and the text below say the same
  const add = (name, className, attributes = {}) => {
    const node = document.createElementNS(SVG, name);
    node.setAttribute("class", className);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    svg.append(node);
    return node;
  };
  const parts = {
    track: add("path", "gauge-track", {d: arc(START, START + SWEEP, 76)}),
    fill: add("path", "gauge-fill"), near: add("path", "gauge-near"), red: add("path", "gauge-red"),
    needle: add("path", "gauge-needle", {d: "M97 100L99 34H101L103 100Z"}),
    hub: add("circle", "gauge-hub", {cx: 100, cy: 100, r: 6}),
    min: add("text", "gauge-end", {x: 30, y: 143}), max: add("text", "gauge-end", {x: 170, y: 143})
  };
  article.classList.add("gauge");
  article.querySelector(".reading").before(svg);
  parts.note = document.createElement("p");
  parts.note.className = "gauge-note";
  article.append(parts.note);
  return parts;
}

const gauges = Array.from(typeof document === "undefined" ? [] : document.querySelectorAll("[data-gauge]"),
  article => ({article, key: article.dataset.gauge, ...buildGauge(article)}));

// format(key, value) gives the text of a value in the units that the person chose.
function renderGauges(readings, prefs, current, format) {
  for (const gauge of gauges) {
    const {key, article} = gauge;
    const value = readings[key];
    const line = gaugeLimit(key, readings, prefs);
    const scale = gaugeScales[key];
    // A limit outside the usual scale stretches it, so the red zone is always visible.
    const span = scale.max - scale.min;
    const min = Math.min(scale.min, line ? line.limit - span / 12 : scale.min);
    const max = Math.max(scale.max, line ? line.limit + span / 12 : scale.max);
    const angle = point => START + SWEEP * (Math.min(max, Math.max(min, point)) - min) / (max - min);
    const state = gaugeState(key, value, line);
    article.dataset.state = state;
    article.classList.toggle("old", value != null && !current);
    gauge.fill.setAttribute("d", value == null || value <= min ? "" : arc(START, angle(value), 76));
    gauge.needle.style.display = value == null ? "none" : "";
    if (value != null) gauge.needle.style.transform = `rotate(${angle(value)}deg)`;
    gauge.red.setAttribute("d", !line ? "" : line.side > 0
      ? arc(angle(line.limit), START + SWEEP, 90) : arc(START, angle(line.limit), 90));
    gauge.near.setAttribute("d", !line || !scale.near ? ""
      : arc(angle(line.limit - scale.near), angle(line.limit), 90));
    gauge.min.textContent = format(key, min).split(" ")[0];
    gauge.max.textContent = format(key, max).split(" ")[0];
    const where = line && `${line.side > 0 ? "acima" : "abaixo"} de ${format(key, line.limit)}`;
    gauge.note.textContent = !line ? "" : state === "red" ? `RED LINE · ${where}`
      : state === "near" ? `Perto da red line · ${where}` : `Red line ${where}`;
  }
}

function markGaugesOld() {
  for (const {article} of gauges) article.classList.add("old");
}
