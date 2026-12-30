const NANOCOM_SIZE = 0x1D00E;
const FUEL_OFFSET = 0x19010;
const MAX_FILE_SIZE = 1024 * 1024;
const MAX_RANGES = 200;

function fileType(name, bytes) {
  if (/\.map$/i.test(name) && bytes.length === NANOCOM_SIZE) return "nanocom";
  if (/\.bin$/i.test(name)) return "bin";
  throw Error("Usa um ficheiro .bin ou um .map Nanocom com o tamanho documentado.");
}

export function compareMaps(original, candidate, originalName, candidateName) {
  if (!original.length || !candidate.length || Math.max(original.length, candidate.length) > MAX_FILE_SIZE) {
    throw Error("Cada ficheiro deve ter entre 1 byte e 1 MiB.");
  }
  const format = fileType(originalName, original);
  if (format !== fileType(candidateName, candidate) || original.length !== candidate.length) {
    throw Error("Os dois ficheiros devem ter o mesmo formato e tamanho.");
  }
  const regions = format === "nanocom"
    ? [["Antes do bloco de combustível", 0, FUEL_OFFSET], ["Bloco de combustível e final do ficheiro", FUEL_OFFSET, original.length]]
    : [["Imagem binária", 0, original.length]];
  const ranges = [];
  const sections = [];
  let changed = 0;
  let rangeCount = 0;
  for (const [region, from, end] of regions) {
    let sectionChanged = 0;
    for (let offset = from; offset < end;) {
      if (original[offset] === candidate[offset]) {
        offset++;
        continue;
      }
      const start = offset;
      while (offset < end && original[offset] !== candidate[offset]) offset++;
      const count = offset - start;
      sectionChanged += count;
      rangeCount++;
      if (ranges.length < MAX_RANGES) ranges.push({start, end: offset - 1, count, region});
    }
    sections.push({region, changed: sectionChanged});
    changed += sectionChanged;
  }
  return {format, length: original.length, changed, rangeCount, ranges, sections};
}

function tuneHint(bytes, format) {
  if (format !== "nanocom") return null;
  const header = new TextDecoder("ascii").decode(bytes.subarray(FUEL_OFFSET, FUEL_OFFSET + 64));
  return header.match(/[a-z]{5}[0-9]{3}/i)?.[0]?.toUpperCase() ?? null;
}

async function describe(file, bytes, format) {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  const sha256 = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
  return {name: file.name, sha256, tune_hint: tuneHint(bytes, format)};
}

function appendRow(container, tag, values) {
  const row = document.createElement(tag);
  for (const [cellTag, value] of values) {
    const cell = document.createElement(cellTag);
    cell.textContent = value;
    row.append(cell);
  }
  container.append(row);
}

if (typeof document !== "undefined") {
  const form = document.getElementById("map-files");
  const result = document.getElementById("map-results");
  const status = document.getElementById("map-status");
  const metadata = document.getElementById("map-metadata");
  const ranges = document.getElementById("map-ranges");
  const compare = document.getElementById("map-compare");
  const download = document.getElementById("map-export");
  let report;

  form.addEventListener("change", () => {
    report = null;
    download.disabled = true;
    result.hidden = true;
    status.textContent = "";
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const {original, candidate} = form.elements;
    const files = [original.files[0], candidate.files[0]];
    for (const input of [original, candidate]) input.disabled = true;
    compare.disabled = true;
    result.hidden = download.disabled = true;
    report = null;
    status.textContent = "A comparar…";
    try {
      if (files.some(file => !file || !file.size || file.size > MAX_FILE_SIZE)) {
        throw Error("Seleciona dois ficheiros não vazios, de até 1 MiB.");
      }
      const [left, right] = await Promise.all(files.map(async file => new Uint8Array(await file.arrayBuffer())));
      const comparison = compareMaps(left, right, files[0].name, files[1].name);
      const [reference, found] = await Promise.all([
        describe(files[0], left, comparison.format), describe(files[1], right, comparison.format),
      ]);
      report = {reference, found, ...comparison, compared_at: new Date().toISOString()};
      metadata.replaceChildren();
      ranges.replaceChildren();
      const rows = [
        ["Formato detetado", comparison.format === "nanocom" ? ".map · tamanho Nanocom documentado" : ".bin · bytes brutos"],
        ["Tamanho de cada ficheiro", `${comparison.length} bytes`],
        ["Referência de fábrica", reference.name],
        ["SHA-256 da referência", reference.sha256],
        ["Mapa encontrado", found.name],
        ["SHA-256 do mapa encontrado", found.sha256],
      ];
      if (comparison.format === "nanocom") {
        rows.push(["ID sugerido · referência", reference.tune_hint ?? "—"], ["ID sugerido · mapa encontrado", found.tune_hint ?? "—"]);
      }
      for (const section of comparison.sections) rows.push([section.region, `${section.changed} bytes diferentes`]);
      for (const row of rows) appendRow(metadata, "div", [["dt", row[0]], ["dd", row[1]]]);
      const hex = value => "0x" + value.toString(16).toUpperCase();
      for (const range of comparison.ranges) {
        appendRow(ranges, "tr", [hex(range.start), hex(range.end), range.count, range.region].map(value => ["td", value]));
      }
      const limit = comparison.rangeCount > comparison.ranges.length ? ` · primeiros ${comparison.ranges.length} intervalos` : "";
      status.textContent = comparison.changed
        ? `${comparison.changed} bytes diferentes em ${comparison.rangeCount} intervalos${limit}. A compatibilidade entre variantes continua por confirmar.`
        : "Ficheiros byte a byte idênticos.";
      result.hidden = download.disabled = false;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      for (const input of [original, candidate]) input.disabled = false;
      compare.disabled = false;
    }
  });

  download.addEventListener("click", () => {
    if (!report) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], {type: "application/json"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = "td5-comparacao-mapas.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
}
