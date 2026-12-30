// Line chart over time with labelled axes, shared by the live charts and the saved trips.
const chartColor = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// A few round values that cover the data.
function niceTicks(low, high, smallest) {
  const wanted = Math.max(high - low, smallest) / 3;
  const power = 10 ** Math.floor(Math.log10(wanted));
  const step = [1, 2, 5, 10].map(value => value * power).find(value => value >= wanted);
  const first = Math.floor(low / step);
  const last = Math.max(first + 1, Math.ceil(high / step));
  return Array.from({length: last - first + 1}, (_, index) => Number(((first + index) * step).toPrecision(12)));
}

function prepareCanvas(canvas) {
  const scale = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  ctx.font = "12px sans-serif";
  return {ctx, width, height};
}

const CHART_LEFT = 46, CHART_RIGHT = 12;

// points: {x, y}, in time order. A step longer than gap leaves a hole in the line.
function drawTimeChart(canvas, points, {from, to, ticks, xLabels, gap, hovered}) {
  const {ctx, width, height} = prepareCanvas(canvas);
  const top = 10, bottom = 22;
  const low = ticks[0], high = ticks.at(-1);
  const x = value => CHART_LEFT + (width - CHART_LEFT - CHART_RIGHT) * (value - from) / (to - from);
  const y = value => height - bottom - (height - top - bottom) * (value - low) / (high - low);
  ctx.lineWidth = 1;
  ctx.strokeStyle = chartColor("--line");
  ctx.fillStyle = chartColor("--muted");
  ctx.textAlign = "right";
  for (const value of ticks) {
    ctx.beginPath();
    ctx.moveTo(CHART_LEFT, y(value));
    ctx.lineTo(width - CHART_RIGHT, y(value));
    ctx.stroke();
    ctx.fillText(value.toLocaleString("pt-PT", {maximumFractionDigits: 3}), CHART_LEFT - 6, y(value) + 4);
  }
  xLabels.forEach(({x: value, text}, index) => {
    ctx.textAlign = index === 0 ? "left" : index === xLabels.length - 1 ? "right" : "center";
    ctx.fillText(text, x(value), height - 5);
  });
  ctx.strokeStyle = ctx.fillStyle = chartColor("--green");
  ctx.lineWidth = 2;
  ctx.lineJoin = "round";
  ctx.beginPath();
  let previous = null;
  for (const point of points) {
    if (previous && point.x - previous.x <= gap) ctx.lineTo(x(point.x), y(point.y));
    else ctx.moveTo(x(point.x), y(point.y));
    previous = point;
  }
  ctx.stroke();
  if (!hovered) return;
  ctx.strokeStyle = chartColor("--muted");
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(x(hovered.x), top);
  ctx.lineTo(x(hovered.x), height - bottom);
  ctx.stroke();
  ctx.strokeStyle = chartColor("--panel");
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(x(hovered.x), y(hovered.y), 5, 0, 2 * Math.PI);
  ctx.fill();
  ctx.stroke();
}

// The point nearest to the pointer, or null.
function pointAt(event, points, from, to) {
  const share = (event.offsetX - CHART_LEFT) / (event.target.clientWidth - CHART_LEFT - CHART_RIGHT);
  const wanted = from + share * (to - from);
  return points.reduce((best, point) =>
    !best || Math.abs(point.x - wanted) < Math.abs(best.x - wanted) ? point : best, null);
}
