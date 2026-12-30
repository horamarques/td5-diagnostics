const el = id => document.getElementById(id);
const formats = {
  coolant: 1, rpm: 0, battery: 2, boost: 2, left_v: 2, right_v: 2,
  speed: 0, map: 2, throttle: 0, inlet_temp: 1, fuel_temp: 1, ambient_temp: 1,
  left_height: 0, right_height: 0, compressor_v: 2, left_valve_v: 2,
  right_valve_v: 2, exhaust_valve_v: 2, maf: 1, ambient_pressure: 2, injection: 2,
  pedal_1: 3, pedal_2: 3, pedal_3: 3, pedal_supply: 3,
  fuel_lph: 2, fuel_l100: 2, rolling_l100: 2, trip_l100: 2, trip_km: 2, trip_liters: 3,
  trip_minutes: 2, idle_minutes: 2, trip_speed: 1
};
const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
let currentTrends = {};
let lastDiagnostic = {};
let engineFaultReport = null;
let slabsReport = null;
// Fault names for all 211 named bits, as X-Y = byte offset + 1, bit + 1. Portuguese
// translation of the Td5 fault table published by github.com/openostler/ostler-pack-lr-d2
// (CC BY-SA 4.0). The ten names kept here before, from Ekaitza Itzali (fault_code_text), sit on the same bits.
const engineFaultDescriptions = {
  "01-1": "Diagnóstico da borboleta de admissão do EGR · sinal baixo registado",
  "01-2": "Diagnóstico da wastegate do turbo · sinal baixo registado",
  "01-3": "Diagnóstico do vácuo do EGR · sinal baixo registado",
  "01-4": "Diagnóstico do indicador de temperatura · sinal baixo registado",
  "01-5": "Pedal do acelerador · problema no sinal 1 · sinal baixo registado",
  "01-6": "Pedal do acelerador · problema no sinal 2 · sinal baixo registado",
  "01-7": "Circuito do medidor de massa de ar (MAF) · sinal baixo registado",
  "01-8": "Circuito do sensor de pressão do coletor (MAP) · sinal baixo registado",
  "02-1": "Circuito do sensor de temperatura do ar de admissão · sinal baixo registado",
  "02-2": "Circuito do sensor de temperatura do combustível · sinal baixo registado",
  "02-3": "Circuito do sensor de temperatura do líquido de refrigeração · sinal baixo registado",
  "02-4": "Tensão da bateria · sinal baixo registado",
  "02-5": "Tensão de referência · sinal baixo registado",
  "02-6": "Circuito do sensor de temperatura do ar ambiente · sinal baixo registado",
  "02-7": "Pedal do acelerador · problema na alimentação · sinal baixo registado",
  "02-8": "Circuito do sensor de pressão ambiente · sinal baixo registado",
  "03-1": "Diagnóstico da borboleta de admissão do EGR · sinal alto registado",
  "03-2": "Diagnóstico da wastegate do turbo · sinal alto registado",
  "03-3": "Diagnóstico do vácuo do EGR · sinal alto registado",
  "03-4": "Diagnóstico do indicador de temperatura · sinal alto registado",
  "03-5": "Pedal do acelerador · problema no sinal 1 · sinal alto registado",
  "03-6": "Pedal do acelerador · problema no sinal 2 · sinal alto registado",
  "03-7": "Circuito do medidor de massa de ar (MAF) · sinal alto registado",
  "03-8": "Circuito do sensor de pressão do coletor (MAP) · sinal alto registado",
  "04-1": "Circuito do sensor de temperatura do ar de admissão · sinal alto registado",
  "04-2": "Circuito do sensor de temperatura do combustível · sinal alto registado",
  "04-3": "Circuito do sensor de temperatura do líquido de refrigeração · sinal alto registado",
  "04-4": "Tensão da bateria · sinal alto registado",
  "04-5": "Tensão de referência · sinal alto registado",
  "04-6": "Circuito do sensor de temperatura do ar ambiente · sinal alto registado",
  "04-7": "Pedal do acelerador · problema na alimentação · sinal alto registado",
  "04-8": "Circuito do sensor de pressão ambiente · sinal alto registado",
  "05-1": "Diagnóstico da borboleta de admissão do EGR · falha atual",
  "05-2": "Diagnóstico da wastegate do turbo · falha atual",
  "05-3": "Diagnóstico do vácuo do EGR · falha atual",
  "05-4": "Diagnóstico do indicador de temperatura · falha atual",
  "05-5": "Pedal do acelerador · problema no sinal 1 · falha atual",
  "05-6": "Pedal do acelerador · problema no sinal 2 · falha atual",
  "05-7": "Circuito do medidor de massa de ar (MAF) · falha atual",
  "05-8": "Circuito do sensor de pressão do coletor (MAP) · falha atual",
  "06-1": "Circuito do sensor de temperatura do ar de admissão · falha atual",
  "06-2": "Circuito do sensor de temperatura do combustível · falha atual",
  "06-3": "Circuito do sensor de temperatura do líquido de refrigeração · falha atual",
  "06-4": "Tensão da bateria · falha atual",
  "06-5": "Tensão de referência · falha atual",
  "06-7": "Pedal do acelerador · problema na alimentação · falha atual",
  "06-8": "Circuito do sensor de pressão ambiente · falha atual",
  "07-1": "Comando da luz do cruise control · sobreaquecimento · falha registada",
  "07-2": "Comando da saída de combustível consumido · sobreaquecimento · falha registada",
  "07-3": "Comando da ventoinha do radiador · sobreaquecimento · falha registada",
  "07-4": "Comando do apoio ativo do motor · sobreaquecimento · falha registada",
  "07-5": "Comando da wastegate do turbo · curto-circuito · falha registada",
  "07-6": "Comando da borboleta de admissão do EGR · curto-circuito · falha registada",
  "07-7": "Comando do modulador de vácuo do EGR · curto-circuito · falha registada",
  "07-8": "Comando do indicador de temperatura · curto-circuito · falha registada",
  "08-1": "Comando da ventoinha do ar condicionado · sobreaquecimento · falha registada",
  "08-2": "Comando da bomba de combustível · sobreaquecimento · falha registada",
  "08-3": "Comando do conta-rotações · sobreaquecimento · falha registada",
  "08-4": "Comando da saída para caixa e ABS · sobreaquecimento · falha registada",
  "08-5": "Comando da embraiagem do ar condicionado · sobreaquecimento · falha registada",
  "08-6": "Comando da luz de avaria (MIL) · sobreaquecimento · falha registada",
  "08-7": "Comando do relé das velas de incandescência · sobreaquecimento · falha registada",
  "08-8": "Comando da luz das velas de incandescência · sobreaquecimento · falha registada",
  "09-1": "Comando da saída de combustível consumido · sem carga (circuito aberto) · falha registada",
  "09-2": "Comando da luz do cruise control · sem carga (circuito aberto) · falha registada",
  "09-3": "Comando da ventoinha do radiador · sem carga (circuito aberto) · falha registada",
  "09-4": "Comando do apoio ativo do motor · sem carga (circuito aberto) · falha registada",
  "09-5": "Comando da wastegate do turbo · sem carga (circuito aberto) · falha registada",
  "09-6": "Comando da borboleta de admissão do EGR · sem carga (circuito aberto) · falha registada",
  "09-7": "Comando do modulador de vácuo do EGR · sem carga (circuito aberto) · falha registada",
  "09-8": "Comando do indicador de temperatura · sem carga (circuito aberto) · falha registada",
  "10-1": "Comando da ventoinha do ar condicionado · sem carga (circuito aberto) · falha registada",
  "10-2": "Comando da bomba de combustível · sem carga (circuito aberto) · falha registada",
  "10-3": "Comando do conta-rotações · sem carga (circuito aberto) · falha registada",
  "10-4": "Comando da saída para caixa e ABS · sem carga (circuito aberto) · falha registada",
  "10-5": "Comando da embraiagem do ar condicionado · sem carga (circuito aberto) · falha registada",
  "10-6": "Comando da luz de avaria (MIL) · sem carga (circuito aberto) · falha registada",
  "10-7": "Comando da luz das velas de incandescência · sem carga (circuito aberto) · falha registada",
  "10-8": "Comando do relé das velas de incandescência · sem carga (circuito aberto) · falha registada",
  "11-1": "Comando da luz do cruise control · sobreaquecimento · falha atual",
  "11-2": "Comando da saída de combustível consumido · sobreaquecimento · falha atual",
  "11-3": "Comando da ventoinha do radiador · sobreaquecimento · falha atual",
  "11-4": "Comando do apoio ativo do motor · sobreaquecimento · falha atual",
  "11-5": "Comando da wastegate do turbo · curto-circuito · falha atual",
  "11-6": "Comando da borboleta de admissão do EGR · curto-circuito · falha atual",
  "11-7": "Comando do modulador de vácuo do EGR · curto-circuito · falha atual",
  "11-8": "Comando do indicador de temperatura · curto-circuito · falha atual",
  "12-1": "Comando da ventoinha do ar condicionado · sem carga (circuito aberto) · falha atual",
  "12-2": "Comando da bomba de combustível · sem carga (circuito aberto) · falha atual",
  "12-3": "Comando do conta-rotações · sem carga (circuito aberto) · falha atual",
  "12-4": "Comando da saída para caixa e ABS · sem carga (circuito aberto) · falha atual",
  "12-5": "Comando da embraiagem do ar condicionado · sem carga (circuito aberto) · falha atual",
  "12-6": "Comando da luz de avaria (MIL) · sem carga (circuito aberto) · falha atual",
  "12-7": "Comando da luz das velas de incandescência · sem carga (circuito aberto) · falha atual · nome por confirmar",
  "12-8": "Comando do relé das velas de incandescência · sem carga (circuito aberto) · falha atual",
  "13-1": "Comando da luz do cruise control · sobreaquecimento · falha atual",
  "13-2": "Comando da saída de combustível consumido · sobreaquecimento · falha atual",
  "13-3": "Comando da ventoinha do radiador · sobreaquecimento · falha atual",
  "13-4": "Comando do apoio ativo do motor · sobreaquecimento · falha atual",
  "13-5": "Comando da wastegate do turbo · curto-circuito · falha atual",
  "13-6": "Comando da borboleta de admissão do EGR · curto-circuito · falha atual",
  "13-7": "Comando do modulador de vácuo do EGR · curto-circuito · falha atual",
  "13-8": "Comando do indicador de temperatura · curto-circuito · falha atual",
  "14-1": "Comando da ventoinha do ar condicionado · sem carga (circuito aberto) · falha atual",
  "14-2": "Comando da bomba de combustível · sem carga (circuito aberto) · falha atual",
  "14-3": "Comando do conta-rotações · sem carga (circuito aberto) · falha atual",
  "14-4": "Comando da saída para caixa e ABS · sem carga (circuito aberto) · falha atual",
  "14-5": "Comando da embraiagem do ar condicionado · sem carga (circuito aberto) · falha atual",
  "14-6": "Comando da luz de avaria (MIL) · sem carga (circuito aberto) · falha atual",
  "14-7": "Comando da luz das velas de incandescência · sem carga (circuito aberto) · falha atual · nome por confirmar",
  "14-8": "Comando do relé das velas de incandescência · sem carga (circuito aberto) · falha atual",
  "15-2": "Sinal da cambota a alta rotação (high speed crank) · falha registada",
  "16-2": "Sinal da cambota a alta rotação (high speed crank) · falha registada",
  "17-2": "Sinal da cambota a alta rotação (high speed crank) · falha atual",
  "19-2": "CAN · erro de receção/transmissão · falha registada",
  "19-3": "CAN · erro de transmissão/receção · falha registada",
  "19-6": "Ruído no sinal do sensor da cambota · falha registada",
  "19-8": "CAN · falha de reinício · falha registada",
  "20-1": "Pressão do turbo insuficiente · falha registada",
  "20-2": "Pressão do turbo excessiva · falha registada",
  "20-4": "Válvula EGR presa aberta · falha registada",
  "20-5": "Válvula EGR presa fechada · falha registada",
  "21-4": "Pedal do acelerador · sinal 1 fora dos limites · falha registada",
  "21-5": "Pedal do acelerador · sinal 2 fora dos limites · falha registada",
  "21-6": "Pedal do acelerador · problema detetado · falha registada",
  "21-7": "Pedal do acelerador · sinais inconsistentes · falha registada",
  "21-8": "Dados de calibração dos injetores corrompidos · falha registada · nome por confirmar",
  "22-1": "Sinal de velocidade do veículo em falta · falha registada",
  "22-3": "Aceleração do veículo fora dos limites do cruise control · falha registada",
  "22-7": "Interruptor Resume do cruise control preso fechado · falha registada",
  "22-8": "Interruptor Set do cruise control preso fechado · falha registada",
  "23-1": "CAN · demasiadas saídas do barramento (bus off) · falha atual",
  "23-2": "CAN · erro de receção/transmissão · falha atual",
  "23-3": "CAN · erro de transmissão/receção · falha atual",
  "23-4": "CAN · modo remoto não detetado · falha atual",
  "23-5": "Pressão do turbo insuficiente nesta viagem · falha atual",
  "23-6": "Ruído no sinal do sensor da cambota · falha atual",
  "24-1": "Pressão do turbo insuficiente · falha atual",
  "24-2": "Pressão do turbo excessiva · falha atual",
  "24-3": "Pressão do turbo excessiva nesta viagem · falha atual",
  "24-4": "Válvula EGR presa aberta · falha atual",
  "24-5": "Válvula EGR presa fechada · falha atual",
  "24-7": "Caixa automática · problema detetado · falha atual",
  "25-4": "Pedal do acelerador · sinal 1 fora dos limites · falha registada",
  "25-5": "Pedal do acelerador · sinal 2 fora dos limites · falha registada",
  "25-6": "Pedal do acelerador · problema detetado · falha atual",
  "25-7": "Pedal do acelerador · sinais inconsistentes · falha atual",
  "25-8": "Dados de calibração dos injetores corrompidos · falha atual",
  "26-1": "Sinal de velocidade do veículo em falta · falha atual",
  "26-2": "Sistema de cruise control · falha atual",
  "26-3": "Aceleração do veículo fora dos limites do cruise control · falha atual",
  "26-7": "Interruptor Resume do cruise control preso fechado · falha atual",
  "26-8": "Interruptor Set do cruise control preso fechado · falha atual",
  "27-1": "Injetor 1 · tempo de carga de pico longo · falha registada",
  "27-2": "Injetor 2 · tempo de carga de pico longo · falha registada",
  "27-3": "Injetor 3 · tempo de carga de pico longo · falha registada",
  "27-4": "Injetor 4 · tempo de carga de pico longo · falha registada",
  "27-5": "Injetor 5 · tempo de carga de pico longo · falha registada",
  "27-6": "Injetor 6 · tempo de carga de pico longo · falha registada",
  "27-7": "Estágio de comando superior dos injetores, depois da injeção · falha registada",
  "28-1": "Injetor 1 · tempo de carga de pico curto · falha registada",
  "28-2": "Injetor 2 · tempo de carga de pico curto · falha registada",
  "28-3": "Injetor 3 · tempo de carga de pico curto · falha registada",
  "28-4": "Injetor 4 · tempo de carga de pico curto · falha registada",
  "28-5": "Injetor 5 · tempo de carga de pico curto · falha registada",
  "28-6": "Injetor 6 · tempo de carga de pico curto · falha registada",
  "28-7": "Estágio de comando superior dos injetores, antes da injeção · falha registada",
  "29-1": "Injetor 1 · tempo de carga de pico longo · falha atual",
  "29-2": "Injetor 2 · tempo de carga de pico longo · falha atual",
  "29-3": "Injetor 3 · tempo de carga de pico longo · falha atual",
  "29-4": "Injetor 4 · tempo de carga de pico longo · falha atual",
  "29-5": "Injetor 5 · tempo de carga de pico longo · falha atual",
  "29-6": "Injetor 6 · tempo de carga de pico longo · falha atual",
  "29-7": "Estágio de comando superior dos injetores, depois da injeção · falha atual",
  "30-1": "Injetor 1 · tempo de carga de pico curto · falha atual",
  "30-2": "Injetor 2 · tempo de carga de pico curto · falha atual",
  "30-3": "Injetor 3 · tempo de carga de pico curto · falha atual",
  "30-4": "Injetor 4 · tempo de carga de pico curto · falha atual",
  "30-5": "Injetor 5 · tempo de carga de pico curto · falha atual",
  "30-6": "Injetor 6 · tempo de carga de pico curto · falha atual",
  "30-7": "Estágio de comando superior dos injetores, antes da injeção · falha atual",
  "31-1": "Injetor 1 · circuito aberto · falha registada",
  "31-2": "Injetor 2 · circuito aberto · falha registada",
  "31-3": "Injetor 3 · circuito aberto · falha registada",
  "31-4": "Injetor 4 · circuito aberto · falha registada",
  "31-5": "Injetor 5 · circuito aberto · falha registada",
  "31-6": "Injetor 6 · circuito aberto · falha registada",
  "32-1": "Injetor 1 · curto-circuito · falha registada",
  "32-2": "Injetor 2 · curto-circuito · falha registada",
  "32-3": "Injetor 3 · curto-circuito · falha registada",
  "32-4": "Injetor 4 · curto-circuito · falha registada",
  "32-5": "Injetor 5 · curto-circuito · falha registada",
  "32-6": "Injetor 6 · curto-circuito · falha registada",
  "33-1": "Injetor 1 · circuito aberto · falha atual",
  "33-2": "Injetor 2 · circuito aberto · falha atual",
  "33-3": "Injetor 3 · circuito aberto · falha atual",
  "33-4": "Injetor 4 · circuito aberto · falha atual",
  "33-5": "Injetor 5 · circuito aberto · falha atual",
  "33-6": "Injetor 6 · circuito aberto · falha atual",
  "34-1": "Injetor 1 · curto-circuito · falha atual",
  "34-2": "Injetor 2 · curto-circuito · falha atual",
  "34-3": "Injetor 3 · curto-circuito · falha atual",
  "34-4": "Injetor 4 · curto-circuito · falha atual",
  "34-5": "Injetor 5 · curto-circuito · falha atual",
  "34-6": "Injetor 6 · curto-circuito · falha atual",
  "35-1": "Injetor 1 · curto-circuito parcial · falha registada",
  "35-2": "Injetor 2 · curto-circuito parcial · falha registada",
  "35-3": "Injetor 3 · curto-circuito parcial · falha registada",
  "35-4": "Injetor 4 · curto-circuito parcial · falha registada",
  "35-5": "Injetor 5 · curto-circuito parcial · falha registada",
  "35-6": "Injetor 6 · curto-circuito parcial · falha registada"
};
// Bits that the Nanocom fault list labels Invalid Fault (OffTrack, AULRO thread 113075) and
// that no other public Td5 list names. The ECU sets some of them on healthy cars.
const undefinedFaults = new Set(("06-6 15-1 15-3 15-4 15-5 15-6 15-7 15-8 16-1 16-3 16-4 16-5 16-6 16-7 16-8 "
  + "17-1 17-3 17-4 17-5 17-6 17-7 17-8 18-1 18-2 18-3 18-4 18-5 18-6 18-7 18-8 19-1 19-4 19-5 19-7 "
  + "20-3 20-6 20-7 20-8 21-1 21-2 21-3 22-2 22-4 22-5 22-6 23-7 23-8 24-6 24-8 25-1 25-2 25-3 "
  + "26-4 26-5 26-6 27-8 28-8 29-8 30-8 31-7 31-8 32-7 32-8 33-7 33-8 34-7 34-8 35-7 35-8").split(" "));
const describeFault = code => engineFaultDescriptions[code] ?? (undefinedFaults.has(code)
  ? "Sem definição na lista de falhas do Nanocom (Invalid Fault) · não corresponde a uma avaria conhecida"
  : "Bit assinalado, sem descrição confirmada");
let configEdited = false;
let currentPrefs = {};
const panelCards = ["coolant", "rpm", "battery", "boost"];
const temperatureFields = ["coolant", "ambient_temp", "inlet_temp", "fuel_temp"];
const pressureFields = ["boost", "map", "ambient_pressure"];
const currentConfig = el("config-form");
let chartDefault = null;
const fieldNames = {
  coolant: "Refrigeração", rpm: "Rotação", battery: "Bateria", boost: "Pressão do turbo",
  left_v: "Alimentação SLS esquerda", right_v: "Alimentação SLS direita", sls: "Luz SLS",
  speed: "Velocidade", inlet_temp: "Temperatura da admissão", fuel_temp: "Temperatura do gasóleo",
  ambient_temp: "Temperatura exterior", map: "MAP", throttle: "Acelerador",
  left_height: "Altura SLS esquerda", right_height: "Altura SLS direita", compressor_v: "Relé do compressor",
  left_valve_v: "Válvula esquerda", right_valve_v: "Válvula direita", exhaust_valve_v: "Válvula de descarga",
  maf: "Caudal de ar", ambient_pressure: "Pressão atmosférica", injection: "Injeção",
  fuel_lph: "Consumo L/h", fuel_l100: "Consumo instantâneo", trip_l100: "Consumo médio",
  pedal_1: "Acelerador · pista 1", pedal_2: "Acelerador · pista 2",
  pedal_3: "Acelerador · pista 3", pedal_4: "Acelerador · pista 4", pedal_supply: "Alimentação do pedal",
  trip_km: "Distância da viagem", trip_liters: "Gasóleo estimado", trip_minutes: "Tempo de viagem",
  idle_minutes: "Tempo ao ralenti", trip_speed: "Velocidade média"
};
const configKeys = ["year", "gearbox", "sls", "ace", "theme", "temperature", "pressure", "chart",
                    "coolant_max", "battery_min", "charging_min", "boost_max", "alert_seconds", "alert_sound",
                    "expected_faults", "auto_record"];

function fillOptions(container, name, keys, selected) {
  if (!container.childElementCount) {
    for (const key of keys) {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.name = name;
      input.value = key;
      const indicator = document.querySelector(`[data-engine-field="${key}"]`);
      label.append(input, fieldNames[key] ?? indicator?.closest("dd").previousElementSibling.textContent ?? key);
      container.append(label);
    }
  }
  for (const input of container.querySelectorAll("input")) input.checked = selected.includes(input.value);
}

function applyPreferences(state) {
  const prefs = state.preferences;
  if (!prefs) return;
  currentPrefs = prefs;
  document.documentElement.dataset.theme = prefs.theme;
  if (chartDefault !== prefs.chart) {
    chartDefault = prefs.chart;
    el("trend-field").value = chartDefault;
  }
  const coolant = el("coolant").closest("article");
  coolant.querySelector("h3").hidden = coolant.querySelector(".reading").hidden = !prefs.cards.includes("coolant");
  for (const key of panelCards.slice(1)) el(key).closest("article").hidden = !prefs.cards.includes(key);
  el("overview").classList.toggle("chart-only", !prefs.cards.some(key => key !== "coolant"));
  for (const [id, hide] of [
    ["tab-gearbox", prefs.gearbox === "manual"], ["tab-sls", prefs.sls === "no"],
    ["tab-ace", prefs.ace === "no"],
  ]) {
    const tab = el(id);
    tab.hidden = hide;
    if (hide && tab.getAttribute("aria-selected") === "true") showTab(el("tab-overview"));
  }
  if (configEdited) return;
  el("usb-url").value = state.usb_url ?? "";
  for (const key of configKeys) currentConfig.elements.namedItem(key).value = prefs[key] ?? "";
  fillOptions(el("card-options"), "cards", panelCards, prefs.cards);
  fillOptions(el("log-options"), "log_fields", state.log_fields, prefs.log_fields);
}

function displayedValue(key, value) {
  if (temperatureFields.includes(key) && currentPrefs.temperature === "F") return value * 1.8 + 32;
  if (pressureFields.includes(key) && currentPrefs.pressure === "kPa") return value * 100;
  return value;
}

function showTab(selected) {
  if (selected.id === "tab-ecu" && !ecuConfig) {
    loadEcuConfig().catch(error => el("ecu-message").textContent = error.message);
  }
  for (const tab of tabs) {
    const active = tab === selected;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    if (active) tab.scrollIntoView({block: "nearest", inline: "nearest"});
    el(tab.getAttribute("aria-controls")).hidden = !active;
  }
}

for (const tab of tabs) {
  tab.addEventListener("click", () => showTab(tab));
  tab.addEventListener("keydown", event => {
    const visible = tabs.filter(item => !item.hidden);
    const position = visible.indexOf(tab);
    const target = {
      ArrowLeft: visible.at(position - 1), ArrowRight: visible[(position + 1) % visible.length],
      Home: visible[0], End: visible.at(-1)
    }[event.key];
    if (!target) return;
    event.preventDefault();
    showTab(target);
    target.focus();
  });
}
let online = false;
let refreshing = false;

function trend(values) {
  const canvas = el("trend");
  const ctx = canvas.getContext("2d");
  const {width, height} = canvas;
  ctx.clearRect(0, 0, width, height);
  ctx.lineWidth = 1;
  ctx.strokeStyle = "#354137";
  ctx.beginPath();
  ctx.moveTo(0, height / 2);
  ctx.lineTo(width, height / 2);
  ctx.stroke();
  if (values.length < 2) return;
  const low = Math.min(...values) - 1;
  const range = Math.max(...values) - low + 1;
  ctx.beginPath();
  values.forEach((value, index) => {
    const x = index * width / (values.length - 1);
    const y = height - height * (value - low) / range;
    if (index === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = "#cced83";
  ctx.lineWidth = 3;
  ctx.stroke();
}

const injectorColors = ["#cced83", "#81d4fa", "#ffb86b", "#f4a3d9", "#c6b3ff"];

function injectorTrend(samples) {
  const canvas = el("injector-trend");
  const ctx = canvas.getContext("2d");
  const {width, height} = canvas;
  ctx.clearRect(0, 0, width, height);
  el("injector-status").textContent = samples.length < 2
    ? "Inicia a monitorização USB para comparar os cinco cilindros. Para avaliar o ralenti, mantém o motor ao ralenti." : "";
  if (samples.length < 2) return;
  const limit = Math.max(1, ...samples.flat().map(Math.abs));
  const middle = height / 2;
  ctx.fillStyle = "#9ca99d";
  ctx.font = "13px sans-serif";
  ctx.fillText(`+${limit}`, 0, 13);
  ctx.fillText("0", 0, middle + 4);
  ctx.fillText(`−${limit}`, 0, height - 2);
  ctx.fillRect(42, middle, width - 42, 1);
  injectorColors.forEach((color, cylinder) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    samples.forEach((values, index) => {
      const x = 42 + index * (width - 44) / (samples.length - 1);
      const y = middle - values[cylinder] * (middle - 8) / limit;
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
  });
}

el("injector-legend").replaceChildren(...injectorColors.map((color, index) => {
  const label = document.createElement("span");
  label.style.color = color;
  label.style.marginInlineEnd = "1rem";
  label.textContent = `● Cilindro ${index + 1}`;
  return label;
}));

function scatter(canvas, xValues, yValues) {
  const ctx = canvas.getContext("2d");
  const {width, height} = canvas;
  ctx.clearRect(0, 0, width, height);
  ctx.strokeStyle = "#566658";
  ctx.strokeRect(4, 4, width - 8, height - 8);
  if (!xValues.length || xValues.length !== yValues.length) return;
  const xMin = Math.min(...xValues);
  const yMin = Math.min(...yValues);
  const xRange = Math.max(1, Math.max(...xValues) - xMin);
  const yRange = Math.max(0.01, Math.max(...yValues) - yMin);
  ctx.fillStyle = "#cced83";
  xValues.forEach((value, index) => {
    const x = 8 + (width - 16) * (value - xMin) / xRange;
    const y = height - 8 - (height - 16) * (yValues[index] - yMin) / yRange;
    ctx.fillRect(x - 2, y - 2, 4, 4);
  });
}

// The browser only allows sound after a click on the page, so the first click unlocks it.
let audio = null;
let mutedAlerts = [];
let soundedAlerts = [];
let lastBeep = 0;

function unlockAudio() {
  audio ??= new AudioContext();
  return audio.resume();
}
document.addEventListener("click", unlockAudio);

function beep() {
  if (audio?.state !== "running") return false;
  for (const start of [0, 0.25, 0.5]) {
    const tone = audio.createOscillator();
    const volume = audio.createGain();
    tone.type = "square";
    tone.frequency.value = 880;
    volume.gain.value = 0.2;
    tone.connect(volume).connect(audio.destination);
    tone.start(audio.currentTime + start);
    tone.stop(audio.currentTime + start + 0.15);
  }
  return true;
}

function renderAlerts(state) {
  const alerts = state.app_alerts ?? [];
  mutedAlerts = mutedAlerts.filter(alert => alerts.includes(alert));
  soundedAlerts = soundedAlerts.filter(alert => alerts.includes(alert));
  const audible = alerts.filter(alert => !mutedAlerts.includes(alert));
  const fresh = audible.some(alert => !soundedAlerts.includes(alert));
  // Alerts repeat every 5 s. Without a connection they sound once, so a parked car stays quiet.
  const repeat = audible.length && !state.reconnecting && Date.now() - lastBeep >= 5000;
  const wanted = state.preferences?.alert_sound !== "no";
  if (wanted && (fresh || repeat) && beep()) {
    lastBeep = Date.now();
    soundedAlerts = alerts;
  }
  el("alert-banner").hidden = !alerts.length;
  const blocked = wanted && audible.length && audio?.state !== "running";
  const text = alerts.map(alert => alert.replace("Alerta da app · ", "")).join(" · ")
    + (blocked ? " · Clica na página para ativar o som" : "");
  // Screen readers announce every change of an alert, so leave an unchanged text alone.
  if (el("alert-text").textContent !== text) el("alert-text").textContent = text;
  el("alert-mute").hidden = !wanted || !audible.length;
  el("alert-mute").onclick = () => {
    mutedAlerts = alerts;
    el("alert-mute").hidden = true;
  };
}

function render(state) {
  online = true;
  renderAlerts(state);
  const demo = state.mode === "demo";
  el("mode").textContent = demo ? "DEMONSTRAÇÃO · DADOS SIMULADOS"
    : state.reconnecting ? "LIGAÇÃO PERDIDA · A RELIGAR"
    : state.monitoring && state.live_sample?.time ? "AO VIVO · DADOS DO CARRO" : "SEM TELEMETRIA DO CARRO";
  el("connection").textContent = state.connection;
  el("usb").disabled = state.busy;
  el("engine-fault-read").disabled = state.busy;
  el("engine-id-read").disabled = state.busy;
  el("slabs-read").disabled = state.busy;
  const identity = state.engine_identity ?? {};
  el("engine-vin").textContent = identity.vin ?? (identity.time ? "Não disponível nesta resposta" : "—");
  el("engine-map").textContent = identity.map_name ?? "—";
  el("engine-fuel-variant").textContent = identity.fuel_variant ?? "—";
  el("engine-homologation").textContent = identity.homologation ?? "—";
  el("engine-part").textContent = [identity.part_number,
    identity.software_number ? `software ${identity.software_number} · por confirmar` : null]
    .filter(Boolean).join(" · ") || (identity.time ? "Não disponível nesta resposta" : "—");
  el("engine-build-date").textContent = identity.build_date ?? "—";
  engineFaultReport = state.engine_faults ?? null;
  const expectedFaults = (state.preferences?.expected_faults ?? "").split(" ").filter(Boolean);
  const reportedFaults = engineFaultReport?.codes ?? [];
  const knownFaults = reportedFaults.filter(code => expectedFaults.includes(code));
  const voidFaults = reportedFaults.filter(code => undefinedFaults.has(code) && !expectedFaults.includes(code));
  const newFaults = reportedFaults.filter(code => !knownFaults.includes(code) && !voidFaults.includes(code));
  const faultCounts = `${newFaults.length} a verificar, ${knownFaults.length} esperadas, ${voidFaults.length} sem definição`;
  el("engine-fault-export").disabled = !engineFaultReport;
  el("engine-fault-summary").textContent = engineFaultReport
    ? `${engineFaultReport.codes.length} · ${faultCounts}` : "—";
  el("engine-fault-details").hidden = !engineFaultReport;
  el("engine-fault-frame").textContent = engineFaultReport?.frame ?? "";
  const faultHistory = state.engine_fault_history ?? [];
  const latestFaults = engineFaultReport ?? faultHistory.at(-1);
  const mafFaults = (latestFaults?.codes ?? []).filter(code => ["01-7", "05-7"].includes(code));
  el("maf-fault-status").textContent = mafFaults.length
    ? mafFaults.map(code => `${code} · ${engineFaultDescriptions[code]}`
      + (expectedFaults.includes(code) ? " · esperada neste carro" : "")).join(" | ")
    : latestFaults ? "Sem códigos 01-7 ou 05-7 na última leitura de falhas."
    : "Lê as falhas do motor no separador Alarmes para verificar os códigos do MAF.";
  el("engine-fault-history").replaceChildren(...faultHistory.map((report, index) => {
    const entry = document.createElement("li");
    const previous = faultHistory[index - 1]?.codes;
    const added = previous ? report.codes.filter(code => !previous.includes(code)) : [];
    const removed = previous ? previous.filter(code => !report.codes.includes(code)) : [];
    const metrics = [
      report.rpm == null ? null : `${report.rpm} rpm`,
      report.battery == null ? null : `${report.battery.toLocaleString("pt-PT")} V`
    ].filter(Boolean);
    entry.textContent = [
      new Date(report.time).toLocaleString("pt-PT"), report.phase, ...metrics,
      report.codes.join(", ") || "Sem códigos",
      added.length ? `Apareceram ${added.join(", ")}` : null,
      removed.length ? `Saíram da lista ${removed.join(", ")}` : null
    ].filter(Boolean).join(" · ");
    return entry;
  }).reverse());
  el("engine-fault-status").textContent = engineFaultReport
    ? `${new Date(engineFaultReport.time).toLocaleString("pt-PT")} · ${engineFaultReport.codes.length
      ? `${engineFaultReport.codes.length} códigos: ${faultCounts}.`
      : "Nenhum código assinalado na resposta da ECU."}`
    : state.diagnostic?.result?.includes("falhas do motor") || state.diagnostic?.result?.includes("códigos do motor")
      ? state.diagnostic.result : "Sem leitura. Termina a monitorização USB antes de iniciar.";
  // Faults to check first, highlighted. Expected and undefined ones follow, dimmed.
  const orderedFaults = [...newFaults, ...knownFaults, ...voidFaults];
  el("engine-fault-codes").replaceChildren(...orderedFaults.map(code => {
    const item = document.createElement("li");
    const expected = expectedFaults.includes(code);
    item.className = newFaults.includes(code) ? "active" : "";
    const lookup = document.createElement("a");
    lookup.href = "https://www.google.com/search?q=" + encodeURIComponent(`Land Rover Td5 fault code ${code}`);
    lookup.target = "_blank";
    lookup.rel = "noopener noreferrer";
    lookup.textContent = code + " · pesquisar";
    const description = document.createElement("span");
    description.textContent = " · " + describeFault(code)
      + (expected ? " · esperada neste carro" : "");
    item.append(lookup, description);
    return item;
  }));
  el("diag-probe").disabled = state.busy;
  el("usb-read").disabled = state.busy;
  el("demo").disabled = state.monitoring;
  for (const id of ["usb-monitor", "quick-monitor"]) {
    const button = el(id);
    button.dataset.monitoring = String(state.monitoring);
    button.disabled = state.monitor_stopping || (state.busy && !state.monitoring);
    button.textContent = state.monitoring ? "Terminar monitorização" : "Iniciar monitorização";
  }
  const liveSample = state.live_sample ?? {};
  const hasLiveSample = liveSample.coolant != null;
  el("usb-save").disabled = !hasLiveSample || state.busy;
  el("config-save").disabled = state.busy;
  applyPreferences(state);
  el("trip-toggle").disabled = !demo;
  el("trip-toggle").dataset.active = String(state.trip_active);
  el("trip-toggle").textContent = state.trip_active ? "Terminar viagem" : "Iniciar nova viagem";
  el("trip-status").textContent = demo ? (state.trip_active ? "Viagem simulada em curso" : "Viagem terminada") : "Sem viagem ativa";
  const diag = state.diagnostic ?? {};
  lastDiagnostic = {...diag, frames: state.detail};
  el("diag-result").textContent = diag.result ?? "Sem teste";
  el("diag-url").textContent = diag.usb_url ?? "—";
  el("diag-time").textContent = diag.completed_at ? new Date(diag.completed_at).toLocaleString("pt-PT") : "—";
  el("diag-keywords").textContent = diag.keywords ?? "—";
  el("diag-export").disabled = !diag.completed_at;
  el("demo").textContent = demo ? "Sair da demonstração" : "Iniciar demonstração";
  el("demo").dataset.enabled = String(demo);
  el("record").disabled = !demo && !state.monitoring && !state.recording;
  el("record").setAttribute("aria-pressed", String(state.recording));
  el("record").textContent = state.recording ? "Parar gravação" : demo ? "Gravar demonstração" : "Gravar dados USB";
  const faultItems = (state.sls_faults ?? []).slice().reverse().map(fault => {
    const item = document.createElement("li");
    const count = fault.fault_count === "" || fault.fault_count == null ? "" : ` · ${fault.fault_count} ocorrências`;
    const description = fault.fault_description ? ` · ${fault.fault_description}` : "";
    item.textContent = `${fault.fault_code} · ${fault.fault_state}${count}${description} · ${new Date(fault.time).toLocaleString("pt-PT")}`;
    return item;
  });
  el("sls-fault-list").replaceChildren(...faultItems);
  const manual = Boolean(state.manual.time);
  el("engine-source").textContent = demo ? "Simulação · atualização de 1 s"
    : hasLiveSample ? `${state.monitoring && !state.monitor_stopping && !state.reconnecting ? "USB · última leitura" : "Última leitura USB"} · ${new Date(liveSample.time).toLocaleString("pt-PT")}` : "Telemetria indisponível";
  for (const label of document.querySelectorAll('[data-source="motor"]')) {
    label.textContent = el("engine-source").textContent;
  }
  const slabs = state.slabs ?? null;
  slabsReport = slabs;
  el("slabs-export").disabled = !slabs;
  const slabsTime = slabs ? new Date(slabs.time).toLocaleString("pt-PT") : "";
  el("sls-source").textContent = demo ? "Simulação" : slabs ? `SLABS por USB · ${slabsTime}`
    : manual ? `Registo manual · ${new Date(state.manual.time).toLocaleString("pt-PT")}` : "Sem leitura do SLABS";
  el("slabs-status").textContent = slabs
    ? `Lido por USB · ${slabsTime} · alimentação dos sensores com escala por confirmar`
    : state.diagnostic?.result?.includes("SLABS") ? state.diagnostic.result
    : "Sem leitura. Com o carro parado e a ignição ligada, termina a monitorização USB antes de ler.";
  const faultCount = block => block ? block.faults.length : "sem leitura";
  const slabsFaultSummary = slabs
    ? `${faultCount(slabs.current_faults)} atuais · ${faultCount(slabs.logged_faults)} registadas` : null;
  el("slabs-fault-status").textContent = slabsFaultSummary ? `Leitura USB · ${slabsFaultSummary}` : "Sem leitura USB.";
  el("slabs-fault-summary").textContent = slabsFaultSummary ?? "—";
  el("slabs-fault-list").replaceChildren(...[["Atual", slabs?.current_faults], ["Registada", slabs?.logged_faults]]
    .flatMap(([kind, block]) => (block?.faults ?? []).map(fault => {
      const item = document.createElement("li");
      item.classList.toggle("active", kind === "Atual");
      item.textContent = `${kind} · byte ${fault.byte}, bit ${fault.bit} · ${fault.text}`;
      return item;
    })));
  const door = slabs?.doors?.at(-1);
  el("slabs-doors").textContent = door ? (door.open ? "Aberta" : "Fechadas") : "—";
  const volts = slabs?.engine?.at(-1) ?? {};
  for (const [id, value] of [["slabs-battery", volts.battery_v], ["slabs-supply", volts.supply_v]]) {
    el(id).textContent = value == null ? "—" : value.toLocaleString("pt-PT", {maximumFractionDigits: 2});
  }
  el("slabs-compressor").textContent = slabs?.compressor_raw ?? "—";
  el("slabs-settings").textContent = slabs?.settings
    ? Object.entries(slabs.settings).map(([lid, raw]) => `${lid}: ${raw ?? "sem leitura"}`).join(" · ") : "—";
  const absInputs = slabs?.abs ?? {};
  for (const [id, key] of [["slabs-neutral", "neutral"], ["slabs-reverse", "reverse"],
                           ["slabs-low", "transfer_low"], ["slabs-difflock", "diff_lock"]]) {
    const active = absInputs.switches?.[key];
    el(id).textContent = active == null ? "—" : active ? "Sim" : "Não";
  }
  for (let wheel = 0; wheel < 4; wheel++) {
    el(`slabs-wheel-speed-${wheel}`).textContent = absInputs.wheel_speeds_raw?.[wheel] ?? "—";
    const sensor = absInputs.wheel_sensor_v?.[wheel];
    el(`slabs-wheel-v-${wheel}`).textContent = sensor == null ? "—"
      : sensor.toLocaleString("pt-PT", {minimumFractionDigits: 2});
  }
  el("slabs-brake").textContent = absInputs.brake_raw ?? "—";
  el("slabs-vin").textContent = slabs?.vin ?? "—";
  el("slabs-software").textContent = slabs?.software?.join(" · ") || "—";
  const height = state.heights?.sample ?? {};
  const slabsReadings = Object.fromEntries(Object.entries({
    left_v: slabs?.supply?.left_v, right_v: slabs?.supply?.right_v,
    left_height: height.left, right_height: height.right
  }).filter(([, value]) => value != null));
  const {left_height_mm: left, right_height_mm: right} = state.manual;
  const mm = value => value == null ? "—" : `${value.toLocaleString("pt-PT")} mm`;
  const difference = left == null || right == null ? "" : left === right ? " · alturas iguais" :
    ` · lado ${left < right ? "esquerdo" : "direito"} mais baixo ${mm(Math.abs(left - right))}`;
  el("sls-measured").textContent = left == null && right == null ? "Sem medições físicas na última observação."
    : `Medição manual · esquerda ${mm(left)} · direita ${mm(right)}${difference}`;
  const readings = demo ? state.row : {...state.manual, ...slabsReadings, ...liveSample};
  for (const output of document.querySelectorAll("[data-engine-field]")) {
    const key = output.dataset.engineField;
    const value = readings[key];
    if (value == null) output.textContent = "—";
    else if (key === "transfer_low") output.textContent = value ? "Baixa" : "Alta";
    else if (typeof value === "boolean") output.textContent = value ? "Ativo" : "Inativo";
    else output.textContent = value.toLocaleString("pt-PT", {maximumFractionDigits: 2});
  }
  for (const [key, decimals] of Object.entries(formats)) {
    const text = readings[key] == null ? "—" :
      displayedValue(key, readings[key]).toLocaleString("pt-PT", {minimumFractionDigits: decimals, maximumFractionDigits: decimals});
    el(key).textContent = key === "fuel_l100" && readings.speed === 0 ? "Parado" : text;
    for (const mirror of document.querySelectorAll(`[data-reading="${key}"]`)) mirror.textContent = text;
    const unit = temperatureFields.includes(key) ? "°" + (currentPrefs.temperature ?? "C")
      : pressureFields.includes(key) ? currentPrefs.pressure ?? "bar" : null;
    if (unit) {
      for (const output of [el(key), ...document.querySelectorAll(`[data-reading="${key}"]`)]) {
        output.nextElementSibling.textContent = unit;
      }
    }
  }
  renderHeights(state);
  el("sls").textContent = readings.sls == null ? "—" : readings.sls ? "Acesa" : "Apagada";
  el("trace").textContent = state.detail.join("\n");
  el("usb-details").hidden = !state.detail.length;
  el("alarm-source").textContent = demo ? "Simulação" : state.monitoring ? "Monitorização USB e registos manuais" : manual ? "Observação anterior" : "Sem leituras";
  el("alarms").replaceChildren(...(state.alarms.length ? state.alarms :
    [demo || manual || state.monitoring ? "Sem alarmes nas leituras disponíveis." : "Estado do veículo desconhecido."]).map(message => {
    const item = document.createElement("li");
    item.textContent = message;
    item.classList.toggle("active", state.alarms.length > 0);
    return item;
  }));
  const alarmCount = state.alarms.length;
  el("alarm-count").textContent = alarmCount || "";
  const alarmSummary = el("overview-alert");
  alarmSummary.classList.toggle("active", alarmCount > 0);
  alarmSummary.textContent = alarmCount
    ? `${demo ? "Simulação" : state.monitoring ? "Alertas disponíveis" : "Último registo manual"} · ${state.alarms.join(" · ")}`
    : demo || manual || state.monitoring ? "Sem alarmes nas leituras disponíveis." : "Estado do veículo desconhecido.";
  currentTrends = demo ? (state.trends ?? {coolant: state.history}) : (state.live_trends ?? {});
  updateTrend();
  scatter(el("maf-rpm"), currentTrends.rpm ?? [], currentTrends.maf ?? []);
  injectorTrend(demo ? [] : state.injector_history ?? []);
  el("boost-rpm").nextElementSibling.firstElementChild.textContent = `${currentPrefs.pressure ?? "bar"} ↑`;
  scatter(el("boost-rpm"), currentTrends.rpm ?? [],
          (currentTrends.boost ?? []).map(value => displayedValue("boost", value)));
  document.dispatchEvent(new CustomEvent("td5-state", {detail: state}));
}

function updateTrend() {
  const selector = el("trend-field");
  el("trend").setAttribute("aria-label", selector.selectedOptions[0].textContent);
  const options = {coolant: `Refrigeração (°${currentPrefs.temperature ?? "C"})`,
                   boost: `Turbo (${currentPrefs.pressure ?? "bar"})`};
  for (const option of selector.options) {
    if (options[option.value]) option.textContent = options[option.value];
  }
  el("trend").setAttribute("aria-label", selector.selectedOptions[0].textContent);
  trend((currentTrends[selector.value] ?? []).map(value => displayedValue(selector.value, value)));
}

el("trend-field").addEventListener("change", updateTrend);

function showError(error) {
  el("error").textContent = error;
  el("error").hidden = !error;
}

async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const response = await fetch("/api/state");
    if (!response.ok) throw Error("Servidor indisponível.");
    const recovered = !online;
    render(await response.json());
    if (recovered) showError("");
  } catch {
    online = false;
    el("mode").textContent = "SERVIDOR INDISPONÍVEL";
    el("engine-source").textContent = "Leituras anteriores";
    el("sls-source").textContent = "Leituras anteriores";
    el("alarm-source").textContent = "Leituras anteriores";
    el("overview-alert").textContent = "Ligação ao servidor interrompida.";
    for (const label of document.querySelectorAll('[data-source="motor"]')) label.textContent = "Leituras anteriores";
    showError("Ligação ao servidor interrompida.");
  } finally {
    refreshing = false;
  }
}

async function action(action, detail = {}) {
  const response = await fetch("/api/action", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({action, ...detail})
  });
  const state = await response.json();
  if (!response.ok) throw Error(state.error);
  showError("");
  if (action !== "decode") render(state);
  return state;
}

function run(name, detail) {
  return action(name, detail).catch(error => showError(error.message));
}

function startProbe() {
  showTab(el("tab-diagnostic"));
  return run("usb");
}
el("usb").onclick = startProbe;
el("diag-probe").onclick = startProbe;
for (const id of ["usb-monitor", "quick-monitor"]) {
  el(id).onclick = event => run(event.currentTarget.dataset.monitoring === "true" ? "stop_monitor" : "monitor_usb");
}
el("alert-test").onclick = async () => {
  await unlockAudio();
  beep();
};
el("usb-read").onclick = () => {
  el("usb-sample-status").textContent = "";
  return run("read_usb");
};
el("usb-save").onclick = async () => {
  try {
    await action("save_usb_sample");
    el("usb-sample-status").textContent = "Leitura guardada no CSV.";
  } catch (error) {
    showError(error.message);
  }
};
el("diag-export").onclick = () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(lastDiagnostic, null, 2)], {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "td5-diagnostico.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
currentConfig.addEventListener("input", () => {
  configEdited = true;
  el("config-saved").textContent = "";
});
el("config-form").onsubmit = async event => {
  event.preventDefault();
  try {
    const form = new FormData(currentConfig);
    const preferences = Object.fromEntries(configKeys.map(key => [key, form.get(key)]));
    for (const key of ["coolant_max", "battery_min", "charging_min", "boost_max"]) {
      preferences[key] = preferences[key] === "" ? null : Number(preferences[key]);
    }
    preferences.alert_seconds = Number(preferences.alert_seconds);
    preferences.cards = form.getAll("cards");
    preferences.log_fields = form.getAll("log_fields");
    const state = await action("config", {usb_url: form.get("usb_url"), preferences});
    configEdited = false;
    applyPreferences(state);
    el("config-saved").textContent = "Configuração guardada.";
  } catch (error) {
    el("config-saved").textContent = error.message;
  }
};
el("decode-form").onsubmit = async event => {
  event.preventDefault();
  const result = el("decode-result");
  try {
    const frame = new FormData(event.currentTarget).get("frame");
    const state = await action("decode", {frame});
    result.textContent = `${state.coolant.toLocaleString("pt-PT")} °C · captura gravada`;
  } catch (error) {
    result.textContent = error.message;
  }
};
el("demo").onclick = () => run(el("demo").dataset.enabled === "true" ? "offline" : "demo");
el("record").onclick = () => run("record", {enabled: el("record").getAttribute("aria-pressed") !== "true"});
el("sls-form").onsubmit = async event => {
  event.preventDefault();
  el("saved").textContent = "";
  const values = new FormData(event.currentTarget);
  try {
    await action("sls", {...Object.fromEntries(values), sls: values.has("sls")});
    el("saved").textContent = "Observação guardada no CSV.";
  } catch (error) {
    showError(error.message);
  }
};

el("trip-toggle").onclick = () => run("trip", {enabled: el("trip-toggle").dataset.active !== "true"});
el("note-form").onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    await action("note", {note: new FormData(form).get("note")});
    form.reset();
    el("note-result").textContent = "Nota guardada no CSV.";
  } catch (error) {
    el("note-result").textContent = error.message;
  }
};

refresh();
setInterval(refresh, 1000);

const ecuSelect = el("ecu-module");
let ecuConfig;

function ecuElement(tag, text) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  return element;
}

function renderEcuModule() {
  const module = ecuConfig.modules.find(item => item.id === ecuSelect.value);
  const draft = ecuConfig.drafts[module.id] ?? {};
  const editor = el("ecu-editor");
  editor.replaceChildren();
  const info = ecuElement("section");
  info.className = "diagnostic-group";
  info.append(ecuElement("h3", "Identificação e leituras"));
  const list = ecuElement("dl");
  for (const name of module.reads) {
    const row = ecuElement("div");
    row.append(ecuElement("dt", name), ecuElement("dd", "—"));
    list.append(row);
  }
  info.append(list);
  editor.append(info);

  if (module.fields.length) {
    const form = ecuElement("form");
    form.className = "ecu-fields";
    for (const field of module.fields) {
      const label = ecuElement("label", field.label);
      const input = ecuElement(field.kind === "select" ? "select" : "input");
      input.name = field.key;
      if (field.kind === "select") {
        input.append(new Option("Sem proposta", ""));
        for (const [value, text] of Object.entries(field.options)) input.append(new Option(text, value));
      } else {
        input.maxLength = {vin: 17, injector: 5, height: 3}[field.kind];
        input.autocomplete = "off";
        if (field.kind === "height") input.inputMode = "numeric";
      }
      input.value = draft[field.key] ?? "";
      label.append(input);
      form.append(label);
    }
    const actions = ecuElement("div");
    actions.className = "toolbar";
    actions.append(ecuElement("button", "Guardar rascunho"));
    const apply = ecuElement("button", "Aplicar à centralina");
    apply.type = "button";
    apply.disabled = true;
    actions.append(apply);
    form.append(actions);
    form.onsubmit = async event => {
      event.preventDefault();
      try {
        await action("ecu_draft", {module: module.id, values: Object.fromEntries(new FormData(form))});
        await loadEcuConfig();
        el("ecu-message").textContent = "Rascunho guardado neste computador.";
      } catch (error) {
        el("ecu-message").textContent = error.message;
      }
    };
    editor.append(form);
  }
  if (module.service.length) {
    const service = ecuElement("section");
    service.className = "diagnostic-group";
    service.append(ecuElement("h3", "Operações de oficina · indisponíveis"));
    const operations = ecuElement("ul");
    for (const name of module.service) operations.append(ecuElement("li", name));
    service.append(operations);
    editor.append(service);
  }
}

async function loadEcuConfig() {
  const response = await fetch("/api/ecu-config");
  if (!response.ok) throw Error("Configuração das centralinas indisponível.");
  const previous = ecuSelect.value;
  ecuConfig = await response.json();
  ecuSelect.replaceChildren(...ecuConfig.modules.map(item => new Option(item.label, item.id)));
  if (previous) ecuSelect.value = previous;
  ecuSelect.disabled = false;
  el("ecu-export").disabled = false;
  renderEcuModule();
}

ecuSelect.onchange = () => {
  el("ecu-message").textContent = "";
  renderEcuModule();
};

el("ecu-export").onclick = () => {
  const report = {source: ecuConfig.source, exported_at: new Date().toISOString(), drafts: ecuConfig.drafts};
  const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "td5-rascunhos-centralinas.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};

el("sls-fault-form").onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const values = Object.fromEntries(new FormData(form));
  values.count = values.count === "" ? null : Number(values.count);
  try {
    await action("sls_fault", values);
    form.reset();
    el("sls-fault-result").textContent = "Falha registada no CSV.";
  } catch (error) {
    el("sls-fault-result").textContent = error.message;
  }
};

el("engine-fault-read").onclick = () => run("read_engine_faults", {phase: el("engine-fault-phase").value});
el("engine-fault-export").onclick = () => {
  if (!engineFaultReport) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify({...engineFaultReport, descriptions: Object.fromEntries(
    engineFaultReport.codes.map(code => [code, engineFaultDescriptions[code]
      ?? (undefinedFaults.has(code) ? describeFault(code) : null)])
  )}, null, 2)], {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "td5-falhas-motor.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};

el("engine-id-read").onclick = () => run("read_engine_identity");

el("slabs-read").onclick = () => run("read_slabs");
el("slabs-export").onclick = () => {
  if (!slabsReport) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(slabsReport, null, 2)], {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "td5-slabs.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
