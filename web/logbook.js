// Fill-ups, services, notes and saved SLABS readings. Loaded after app.js and trips.js.
let logbookRevision = null;

const kilometres = value => `${tripNumber(value, 0)} km`;
const rowButton = (text, label, run) => {
  const button = document.createElement("button");
  button.className = "secondary";
  button.textContent = text;
  button.setAttribute("aria-label", label);
  button.onclick = run;
  return button;
};

function tableRow(texts, buttons) {
  const row = document.createElement("tr");
  row.append(...texts.map(text => {
    const cell = document.createElement("td");
    cell.textContent = text;
    return cell;
  }));
  const actions = document.createElement("td");
  actions.append(...buttons);
  row.append(actions);
  return row;
}

function listItem(text) {
  const item = document.createElement("li");
  item.textContent = text;
  return item;
}

function comparisonText(fillup) {
  if (!fillup.full) return "parcial, conta no próximo cheio";
  if (fillup.l100 == null) return "ponto de partida";
  return fillup.problem ? `não usado: ${fillup.problem}` : "usado na correção";
}

function renderFillups(fillups) {
  el("fillup-table").hidden = !fillups.length;
  el("fillup-rows").replaceChildren(...fillups.map(fillup => tableRow(
    [tripDate(fillup.at), tripNumber(fillup.km, 0), tripNumber(fillup.liters, 2), tripNumber(fillup.l100, 1),
     tripNumber(fillup.estimated_l100, 1), comparisonText(fillup)],
    [rowButton("Apagar", `Apagar o abastecimento de ${tripDate(fillup.at)}`, () => {
      if (confirm(`Apagar o abastecimento de ${tripDate(fillup.at)}?`)) run("delete_record", {kind: "fillups", id: fillup.id});
    })])));
}

function renderServices(services) {
  el("service-table").hidden = !services.length;
  el("service-rows").replaceChildren(...services.map(service => tableRow(
    [service.name, kilometres(service.interval_km), kilometres(service.history[0].km), kilometres(service.due_km),
     service.remaining_km == null ? "—" : service.remaining_km < 0
       ? `passou ${kilometres(-service.remaining_km)}` : kilometres(service.remaining_km)],
    [rowButton("Feito", `Marcar ${service.name} como feito`, () => serviceDone(service)),
     rowButton("Apagar", `Apagar ${service.name}`, () => {
       if (confirm(`Apagar «${service.name}» e o seu histórico?`)) run("delete_record", {kind: "services", id: service.id});
     })])));
}

function serviceDone(service) {
  const total = tripState.odometer?.km;
  const answer = prompt(`A quantos quilómetros foi feito «${service.name}»?`, total == null ? "" : String(Math.round(total)));
  if (answer === null) return;
  const km = Number(answer.replace(/\s/g, "").replace(",", "."));
  if (!answer.trim() || !Number.isFinite(km)) showError("Introduz os quilómetros só com algarismos.");
  else run("service_done", {id: service.id, km});
}

function renderSlabsHistory(readings) {
  const names = list => list == null ? "sem leitura" : list.join(", ") || "nenhuma";
  el("slabs-history-empty").hidden = readings.length > 0;
  el("slabs-history").replaceChildren(...readings.map(reading => listItem([
    tripDate(reading.at), `registadas: ${names(reading.logged)}`, `atuais: ${names(reading.current)}`,
    reading.appeared.length ? `apareceram ${reading.appeared.join(", ")}` : null,
    reading.gone.length ? `saíram ${reading.gone.join(", ")}` : null,
    reading.left == null ? null : `alturas ${reading.left} e ${reading.right}`,
    reading.battery_v == null ? null : `${tripNumber(reading.battery_v, 1)} V`
  ].filter(Boolean).join(" · "))));
}

function renderCorrection(state) {
  const correction = state.mode === "demo" ? null : state.fuel_correction;
  const change = correction && (correction.factor - 1) * 100;
  const count = correction?.intervals === 1 ? "1 comparação" : `${correction?.intervals} comparações`;
  const short = correction ? `Corrigido ${change >= 0 ? "+" : "−"}${tripNumber(Math.abs(change), 1)}% · ${count}` : "";
  el("fuel-correction-short").textContent = short || "Sem correção";
  el("fuel-correction").textContent = correction
    ? `${short} entre depósitos cheios. O CSV e a base de dados guardam sempre a estimativa original.`
    : "Ainda sem correção. O consumo mostrado é a estimativa da centralina.";
  el("fuel-correction-note").textContent = correction ? `O consumo está corrigido pelos abastecimentos (${count}).`
    : "O consumo ainda não foi comparado com um abastecimento real.";
}

function reminderText(reminders) {
  return reminders.map(({name, remaining_km: left}) =>
    `${name}: ${left < 0 ? `passou ${kilometres(-left)}` : `faltam ${kilometres(left)}`}`).join(" · ");
}

async function loadLogbook(revision) {
  logbookRevision = revision;
  try {
    const book = await tripRequest("/api/logbook");
    renderFillups(book.fillups);
    renderServices(book.services);
    renderSlabsHistory(book.slabs);
    el("note-list").replaceChildren(...book.notes.map(({time, note}) =>
      listItem(`${new Date(time).toLocaleDateString("pt-PT")} · ${note}`)));
  } catch (error) {
    showError(error.message);
  }
}

document.addEventListener("td5-state", ({detail: state}) => {
  renderCorrection(state);
  el("service-reminder").hidden = !state.service_reminders.length;
  el("service-reminder").textContent = `Serviços · ${reminderText(state.service_reminders)}`;
  // The remaining distance changes while driving.
  const revision = `${state.logbook_revision} ${state.trip_revision} ${Math.floor(state.odometer?.km ?? -1)}`;
  if (revision !== logbookRevision) loadLogbook(revision);
});

function logbookForm(id, name, resultId, read) {
  el(id).onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget;
    try {
      await action(name, read(new FormData(form)));
      form.reset();
      el(resultId).textContent = "Guardado.";
    } catch (error) {
      el(resultId).textContent = error.message;
    }
  };
}

logbookForm("fillup-form", "fillup", "fillup-result", form => ({
  km: Number(form.get("km")), liters: Number(form.get("liters")), full: form.has("full"),
  at: form.get("at") ? new Date(form.get("at")).getTime() / 1000 : null
}));
logbookForm("service-form", "add_service", "service-result", form => ({
  name: form.get("name"), interval_km: Number(form.get("interval_km")),
  last_km: form.get("last_km") === "" ? null : Number(form.get("last_km"))
}));
