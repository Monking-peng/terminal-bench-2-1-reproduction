const DATA_PATH = "./data/summary.json";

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

function bindSummary(data) {
  document.querySelectorAll("[data-field]").forEach((element) => {
    const value = getPath(data, element.dataset.field);
    if (value !== undefined && value !== null) element.textContent = String(value);
  });

  document.querySelectorAll("[data-short-hash]").forEach((element) => {
    const value = getPath(data, element.dataset.shortHash);
    if (typeof value === "string") {
      element.textContent = value.slice(0, 12);
      element.title = value;
    }
  });

  document.querySelectorAll("[data-format-bytes]").forEach((element) => {
    const value = getPath(data, element.dataset.formatBytes);
    element.textContent = formatBytes(value);
  });
}

async function loadSummary() {
  try {
    const response = await fetch(DATA_PATH, { cache: "no-store" });
    if (!response.ok) throw new Error(`summary request failed: ${response.status}`);
    bindSummary(await response.json());
  } catch (error) {
    console.warn("Using the audited values embedded in the page.", error);
  }
}

function updateReadingProgress() {
  const root = document.documentElement;
  const scrollable = root.scrollHeight - root.clientHeight;
  const progress = scrollable > 0 ? (root.scrollTop / scrollable) * 100 : 0;
  document.querySelector("#reading-progress").style.width = `${progress}%`;
}

function enableReveals() {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

  const targets = [
    ...document.querySelectorAll(
      ".section-heading, .control-cell, .fact-grid article, .baseline-board article, .baseline-status, .pipeline li, .brain-hands > div, .finding-layout > *, .ledger article, .release-panel"
    ),
  ];
  targets.forEach((target) => target.setAttribute("data-reveal", ""));
  document.body.classList.add("reveal-ready");

  const observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("is-visible");
        observer.unobserve(entry.target);
      });
    },
    { rootMargin: "0px 0px -8% 0px", threshold: 0.08 }
  );
  targets.forEach((target) => observer.observe(target));
}

loadSummary();
enableReveals();
updateReadingProgress();
window.addEventListener("scroll", updateReadingProgress, { passive: true });
window.addEventListener("resize", updateReadingProgress);
