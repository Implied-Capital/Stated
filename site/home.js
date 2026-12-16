"use strict";

// Keep previously shared examples reachable on their dedicated pages.
function followExample() {
  if (location.hash === "#example") location.replace("features/#example");
  if (location.hash === "#dates") location.replace("risk-model/#map");
}
followExample();
window.addEventListener("hashchange", followExample);

// One row per month, two sources. Changing the cutoff changes only the
// selected reading and citation, never the available history in the table.
const cutoffs = document.querySelector("fieldset");
function inspect() {
  const selected = cutoffs.querySelector(":checked");
  const row = selected.closest("label");
  const date = new Date(row.querySelector("time").textContent);
  const day = date.toLocaleDateString("en-US", { month: "long", day: "numeric", timeZone: "UTC" });
  const call = Number(selected.value);
  document.querySelectorAll("blockquote").forEach((quote, i) => quote.hidden = i !== call);
  document.querySelector("#document").textContent = ["North", "North · FY2024 Q4", "North · FY2025 Q1"][call];
  document.querySelector("#published").textContent = ["Jan 31, 2025", "Feb 12, 2025", "May 7, 2025"][call];
  document.querySelector("#reason").textContent = [
    "The first call arrives in February. January’s reading stays missing.",
    "On " + day + ", the latest call was February 12. The next call wasn’t available until May 7.",
    "The May 7 call reported a decline. It replaces February’s figure for the " + day + " reading."
  ][call];
}
cutoffs.addEventListener("change", inspect);
inspect();

const views = document.querySelectorAll(".views button");
document.getElementById("show-python").addEventListener("click", () => {
  document.querySelector('[aria-controls="python"]').click();
});
for (const button of views) {
  button.addEventListener("click", () => {
    for (const view of views) {
      view.setAttribute("aria-pressed", view === button);
      document.getElementById(view.getAttribute("aria-controls")).hidden = view !== button;
    }
  });
}

for (const button of document.querySelectorAll("[data-copy]")) {
  let reset;
  button.addEventListener("click", async () => {
    const code = document.getElementById(button.dataset.copy);
    try {
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = "Copied";
    } catch {
      getSelection().selectAllChildren(code);
      button.textContent = "Selected · copy manually";
    }
    clearTimeout(reset);
    reset = setTimeout(() => button.textContent = "Copy", 2200);
  });
}

// The illustration interpolates between irregular lines of type and a fixed
// array. Keep every word and cell in the same place after a resize.
const canvas = document.querySelector("canvas");
const ctx = canvas.getContext("2d");
const theme = matchMedia("(prefers-color-scheme: dark)");

function draw() {
  const scale = Math.max(2, devicePixelRatio) * canvas.clientWidth / 560;
  canvas.width = 560 * scale;
  canvas.height = 370 * scale;
  ctx.scale(scale, scale);
  const ink = theme.matches ? "#e8ecfd" : "#222730";
  const blue = theme.matches ? "#739aff" : "#1945fa";
  const rule = ctx.createLinearGradient(140, 0, 357, 0);
  rule.addColorStop(0, ink);
  rule.addColorStop(.5, blue);
  rule.addColorStop(1, blue);
  let seed = 17;
  const random = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  for (let i = 0; i < 64; i++) {
    const y = 43 + i * 4 + 5 * Math.floor(i / 10);
    const edge = 131 + 18 * Math.cos(i * .19) + random() * 6;
    const end = i % 10 === 9 || i === 63 ? edge - 50 : edge;
    ctx.fillStyle = ink;
    for (let x = 12; x < end - 3;) {
      const width = Math.min(5 + random() * 25, end - x);
      ctx.globalAlpha = .3 + random() * .58;
      ctx.fillRect(x, y - .85, width, 1.7);
      x += width + 3;
    }
    const z = 45 + ((i % 32) * 2 + Math.floor(i / 32)) * 4.5;
    ctx.globalAlpha = .66;
    ctx.strokeStyle = rule;
    ctx.lineWidth = .9;
    ctx.beginPath();
    ctx.moveTo(edge + 3, y);
    ctx.bezierCurveTo(255 + 92 * Math.cos(i * .14), y, 310 + 115 * Math.cos(i * .14 + 1.1), z, 407, z);
    ctx.stroke();
    ctx.fillStyle = blue;
    for (let j = 0; j < 18; j++) {
      ctx.globalAlpha = .12 + .87 * random() ** 1.2;
      ctx.fillRect(413 + j * 7.7, z - 1.65, 5.7, 3.25);
    }
  }
}
new ResizeObserver(draw).observe(canvas);
theme.addEventListener("change", draw);
