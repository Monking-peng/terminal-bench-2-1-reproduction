const DATA_PATH = "./data/summary.json";
const NUMBER_FORMATTER = new Intl.NumberFormat("en-US");

function getPath(object, path) {
  return path.split(".").reduce((value, key) => value?.[key], object);
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes)) return "";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit += 1;
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

function formatInteger(value) {
  return Number.isSafeInteger(value) ? NUMBER_FORMATTER.format(value) : "";
}

function bindSummary(data) {
  document.querySelectorAll("[data-field]").forEach((element) => {
    const value = getPath(data, element.dataset.field);
    if (value !== undefined && value !== null) element.textContent = String(value);
  });

  document.querySelectorAll("[data-short-hash]").forEach((element) => {
    const value = getPath(data, element.dataset.shortHash);
    if (typeof value !== "string") return;
    element.textContent = value.slice(0, 12);
    element.title = value;
  });

  document.querySelectorAll("[data-format-bytes]").forEach((element) => {
    const value = getPath(data, element.dataset.formatBytes);
    element.textContent = formatBytes(value);
  });

  document.querySelectorAll("[data-format-integer]").forEach((element) => {
    const value = getPath(data, element.dataset.formatInteger);
    element.textContent = formatInteger(value);
  });
}

async function loadSummary() {
  try {
    const response = await fetch(DATA_PATH, { cache: "no-store" });
    if (!response.ok) throw new Error(`summary request failed: ${response.status}`);
    bindSummary(await response.json());
  } catch (error) {
    console.warn("Using the audited fallback values embedded in the page.", error);
  }
}

loadSummary();
