// Live rear heights and their millimetre calibration. Uses action() and showError() from app.js.
const heightSides = {left: "esquerda", right: "direita"};
const heightEl = id => document.getElementById(id);

function heightNote(side, heights) {
  const sample = heights.sample;
  if (!sample) return "";
  if (sample.implausible.includes(side)) return "Leitura fora do normal. Verifica o sensor e a sua ligação.";
  const mm = sample[`${side}_mm`];
  const values = heights.history.map(pair => pair[side === "left" ? 0 : 1]);
  const range = values.length > 1 ? `último minuto ${Math.min(...values)} a ${Math.max(...values)}` : "";
  const height = mm == null ? "sem calibração em mm"
    : `${heights.calibration[side].estimated ? "≈ " : ""}${mm.toLocaleString("pt-PT")} mm`;
  return [height, range].filter(Boolean).join(" · ");
}

function renderHeights(state) {
  const heights = state.heights;
  const demo = state.mode === "demo";
  const button = heightEl("heights-live");
  button.textContent = heights.stopping ? "A parar…" : heights.active ? "Parar alturas ao vivo" : "Ver alturas ao vivo";
  button.dataset.active = heights.active;
  button.disabled = heights.stopping || (state.busy && !heights.active);
  for (const side of Object.keys(heightSides)) {
    heightEl(`${side}-height-note`).textContent = demo ? "" : heightNote(side, heights);
  }
  heightEl("heights-status").textContent = heights.stopping ? "A terminar a leitura das alturas…"
    : heights.active
    ? heights.missed ? `Sem resposta há ${heights.missed} leituras. Os valores são os últimos recebidos.`
      : heights.sample ? `Ao vivo · ${new Date(heights.sample.time).toLocaleTimeString("pt-PT")}` : "A ligar ao SLABS…"
    : heights.sample ? `Parado · última leitura ${new Date(heights.sample.time).toLocaleString("pt-PT")}`
    : "Alturas ao vivo paradas.";
  heightEl("height-calibration-state").textContent = Object.entries(heightSides).map(([side, name]) => {
    const {points, estimated} = heights.calibration[side];
    return `${name}: ${points === 0 ? "sem medições"
      : `${points} ${points === 1 ? "medição" : "medições"}${estimated ? ", escala aproximada" : ""}`}`;
  }).join(" · ");
}

heightEl("heights-live").onclick = event =>
  run(event.currentTarget.dataset.active === "true" ? "stop_heights" : "monitor_heights");
heightEl("height-calibration-form").onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const result = heightEl("height-calibration-result");
  const values = Object.fromEntries(Array.from(new FormData(form), ([key, value]) =>
    [key, value === "" ? null : Number(value)]));
  try {
    await action("calibrate_height", values);
    form.reset();
    result.textContent = "Medição guardada.";
  } catch (error) {
    result.textContent = error.message;
  }
};
heightEl("height-calibration-clear").onclick = async () => {
  if (!confirm("Apagar todas as medições da calibração das alturas?")) return;
  await run("clear_height_calibration");
  heightEl("height-calibration-result").textContent = "Calibração apagada.";
};
