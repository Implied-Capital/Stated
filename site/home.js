"use strict";

// Keep previously shared examples reachable on their dedicated pages.
function followExample() {
  if (location.hash === "#example") location.replace("features/#example");
  if (location.hash === "#calls") location.replace("#start");
  if (location.hash === "#dates") location.replace("risk-model/#map");
}
followExample();
window.addEventListener("hashchange", followExample);

// The question and readings come from the destocking run in docs/examples/inventory/experiment.md.
const readings = [
  {
    date: "2023-03-31", company: "HP", value: null,
    filed: "2023-03-01", form: "10-Q", path: "47217/000004721723000019/hpq-20230131.htm",
    quote: ["… we continued to experience ", "overall demand weakness and elevated industry wide reseller inventory", ", particularly in Personal Systems …"],
    reason: "HP mentions weak demand and high inventories together. It leaves open whether one caused the other."
  },
  {
    date: "2023-06-30", company: "HP", value: "yes",
    filed: "2023-05-31", form: "10-Q", path: "47217/000004721723000038/hpq-20230430.htm",
    quote: ["The decline in unit volume is due to demand softness and ", "elevated industry-wide reseller inventory", "."],
    reason: "This quarter HP explicitly links lower PC sales volume to excess stock at resellers."
  },
  {
    date: "2023-03-31", company: "Caterpillar", value: "other",
    filed: "2023-02-15", form: "10-K", path: "18230/000001823023000011/cat-20221231.htm",
    quote: ["Dealers ", "increased their inventories about $2.4 billion", " in 2022, compared to a decrease of about $100 million in 2021."],
    reason: "Dealers added stock in the reporting year. The drawdown happened a year earlier."
  },
  {
    date: "2023-06-30", company: "Caterpillar", value: "yes",
    filed: "2023-05-03", form: "10-Q", path: "18230/000001823023000022/cat-20230331.htm",
    quote: ["Dealer inventory increased during the first quarter of 2022, compared with ", "a decrease during the first quarter of 2023", "."],
    reason: "Caterpillar linked lower sales volume in Latin America to dealers drawing down construction equipment inventories."
  },
  {
    date: "2023-03-31", company: "Qualcomm", value: "yes",
    filed: "2023-02-02", form: "10-Q", path: "804328/000080432823000006/qcom-20221225.htm",
    quote: ["… $1.5 billion in lower chipset shipments to certain major OEMs … ", "customers drawing down on their elevated inventory levels", " …"],
    reason: "Qualcomm attributed part of the decline in handset chip shipments to customers using stock they already had."
  },
  {
    date: "2023-06-30", company: "Qualcomm", value: "yes",
    filed: "2023-05-03", form: "10-Q", path: "804328/000080432823000023/qcom-20230326.htm",
    quote: ["… lower IoT revenues, primarily driven by a decrease in demand … ", "customers drawing down on their elevated inventory levels", " …"],
    reason: "Qualcomm also linked weaker demand for its IoT products to customers drawing down stock."
  }
];

const results = document.querySelector(".results");
const body = results.querySelector("tbody");
const sourceURL = row => "https://www.sec.gov/Archives/edgar/data/" + row.path;
function selectReading(row) {
  Array.from(body.rows).forEach((tr, i) => tr.querySelector("button").setAttribute("aria-pressed", readings[i] === row));
  const link = document.querySelector("#report");
  link.textContent = row.company + " · " + row.form + " ↗";
  link.href = sourceURL(row);
  document.querySelector("#filed").textContent = "Filed " + row.filed;
  const mark = document.createElement("mark");
  mark.textContent = row.quote[1];
  document.querySelector("#quote").replaceChildren("“" + row.quote[0], mark, row.quote[2] + "”");
  document.querySelector("#explain").textContent = row.reason;
}
for (const row of readings) {
  const tr = body.insertRow();
  tr.insertCell().textContent = row.date;
  const button = document.createElement("button");
  button.textContent = row.company;
  button.setAttribute("aria-label", row.company + ", " + row.date + ", " + row.value);
  button.addEventListener("click", () => {
    finishTyping();
    selectReading(row);
  });
  tr.insertCell().append(button);
  const value = tr.insertCell();
  value.textContent = String(row.value);
  value.className = String(row.value);
}
selectReading(readings[1]);

// The question types itself once in view and the readings appear when it ends.
// Keep the whole question in flow so lines never rewrap as the cursor moves.
const idea = document.querySelector("#idea p");
const question = idea.textContent;
const motion = matchMedia("(prefers-reduced-motion: reduce)");
const typed = document.createElement("span");
const remaining = document.createElement("span");
remaining.style.visibility = "hidden";
let frame;
function finishTyping() {
  observer.disconnect();
  cancelAnimationFrame(frame);
  idea.textContent = question;
  idea.style.visibility = "";
  results.classList.remove("typing");
}
function typeDefinition() {
  observer.disconnect();
  const start = performance.now();
  idea.style.visibility = "";
  idea.setAttribute("aria-label", question);
  idea.replaceChildren(typed, remaining);
  results.classList.add("typing");
  function type(now) {
    const count = Math.max(0, Math.floor((now - start) / 20));
    if (count >= question.length) return finishTyping();
    typed.textContent = question.slice(0, count);
    remaining.textContent = question.slice(count);
    frame = requestAnimationFrame(type);
  }
  type(start);
}
const observer = new IntersectionObserver(entries => {
  if (entries.some(entry => entry.intersectionRatio >= 0.5)) typeDefinition();
}, { threshold: 0.5 });
if (!motion.matches) {
  idea.style.visibility = "hidden";
  observer.observe(idea);
}
motion.addEventListener("change", finishTyping);

// The header shows its hairline only once the page has scrolled under it.
const header = document.querySelector("header");
const lift = () => header.classList.toggle("scrolled", scrollY > 4);
addEventListener("scroll", lift, { passive: true });
lift();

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

// The hero is the destocking run itself: the 64 companies with at least one
// yes, in alphabetical order, over the 20 quarter-end cutoffs of 2021–2025.
// Each row holds a status per cutoff: y yes, o other, n no passage found,
// u unsure, - no filing.
const panel = [
  ["3M", "unnnnnnnnynnnonnnnnn"],
  ["Advanced Energy Industries", "nnnnnnnnyyyynyyyyyyy"],
  ["Advanced Micro Devices", "uuuuuuuyyyyyyyyyyuuu"],
  ["Allegheny Technologies", "nnunnnnnnnnnnnnnnnyn"],
  ["Amcor", "nnnnnnnnnnyyyyyyyynn"],
  ["Apergy", "nnnnnnnnnnnnnnnynn--"],
  ["AptarGroup", "nyyyynnnonyyyuuuynnn"],
  ["Armstrong World Industries", "nnnnnyyyynonnnnnnnnn"],
  ["Arrow Electronics", "unnnunnnunnnyyyyyoou"],
  ["Ashland", "nuuunnuuyuyynuuuuuuu"],
  ["Avery Dennison", "nnnnnnnnyyyyyuuuunun"],
  ["Bristol-Myers Squibb", "uyuuuuuouuuuuuuuuuuu"],
  ["Brown-Forman", "yyyyoooyyyyyyyyooyoy"],
  ["Caterpillar", "yooyooyooyyyyuyyyyyy"],
  ["Cisco Systems", "uuuuuuuuuuuuyuuuuuuu"],
  ["Cleveland-Cliffs", "nunnnyyuyuuuunnnnnnn"],
  ["Colgate-Palmolive", "yyyyyyyyyyuyyyyyyyyy"],
  ["Corning", "unuuunnnnyyyynnnnnuu"],
  ["Crane", "nnnnnnnnnnnynnyynnnn"],
  ["Credit Acceptance", "yyooooouonnnunnnnnnn"],
  ["Danaher", "nnnnnnnnynnyyyyyynnn"],
  ["E. I. du Pont de Nemours", "nnnnnnnnnnyyyyyyunnn"],
  ["Enphase Energy", "unnnunnnunnnyyyyyyon"],
  ["Fastenal", "unnnnnnnnnnnnnnyynnn"],
  ["Fortune Brands Home & Security", "unnnunnyynuuuuuuunnn"],
  ["Fossil Group", "unnnnnyyuuyyyyyyyyyy"],
  ["Generac", "nnnnnnnoyyynnnnnnnnn"],
  ["Gilead Sciences", "uouyuuuuuuyuouuuuuuu"],
  ["Goodyear Tire & Rubber", "nnnnnnnynyyyynyuuunu"],
  ["Hain Celestial", "nynnnuunyuunnnnnnnnn"],
  ["Hanesbrands", "unooonyyonyuunnnunnn"],
  ["HP", "uuuunnnuuyyynnnunnnu"],
  ["Hubbell", "nnnnnnnnnyyyyyyyynnn"],
  ["IDEX", "nnnnnnnnnyyyynnnynnn"],
  ["II-VI", "nnnnnnnnnnunnyynnnun"],
  ["Ingersoll-Rand plc", "nnnnnnnnnnnnyyoonnny"],
  ["Inspire Medical Systems", "nnnnnnnnnnnnnnnnnuuy"],
  ["International Paper", "nnnnnnnyyyyyynnunnnn"],
  ["Keurig Dr Pepper", "nnnnnnonnuouunnnnuyy"],
  ["Kontoor Brands", "unnnunnyyunnuyyyynnn"],
  ["Lamb Weston", "nnonnnnnnnyyyynn-nnn"],
  ["Mattel", "unnnunnnynnnunnnunnn"],
  ["Merck", "unnnunnnunnnunynyyyy"],
  ["Micron Technology", "uuuuuu-yny-yuu-uny-n"],
  ["Microsoft", "uuuuuuuuuyyuuuuuuuuu"],
  ["Mosaic", "nnnnnnyuuonnnuoonnnn"],
  ["Newell Brands", "nnnnnoyyyyuuuuuuunny"],
  ["NewMarket", "nnnnnnnnnyyyynnnnnnn"],
  ["Nvidia", "uuuuuuuyyyyooouuuuuy"],
  ["Olin", "nnnnnnnnynnnonnuunnu"],
  ["Perrigo", "unyyynnnynnnnyyyynno"],
  ["Pfizer", "nonnnuynuuuuuuuunnnn"],
  ["Premier", "nnnnnnnnnyyyyynnnnnn"],
  ["Qorvo", "uunnnoonyyyyyyoooonn"],
  ["Qualcomm", "uuuuuuuyyyyyyyyyuuuu"],
  ["Sensata Technologies", "ynnnunnynnyyyyyyynnn"],
  ["Super Micro Computer", "nnunnnunnnunnn--nnyn"],
  ["Tandem Diabetes Care", "nnnnnnnnnnnnuuuuuuuy"],
  ["Teleflex", "unnnunnnunnnunnyynnn"],
  ["Trex", "nnnnnnoyyuounnnnnoon"],
  ["Trimble", "unnnunnyynnyy---uynn"],
  ["Ultragenyx", "nnnnnnnnnnnynnnnnnnn"],
  ["Vista Outdoor", "nunnnuunyyyyyynn----"],
  ["Watts Water Technologies", "nnnnunnnynnnnnyyyyyy"],
];
const canvas = document.querySelector("canvas");
const ctx = canvas.getContext("2d");
const WIDTH = 560, HEIGHT = 370, COLUMN = WIDTH / 20;
let head, pitch, pointed = null;

function draw() {
  const scale = Math.max(2, devicePixelRatio) * canvas.clientWidth / WIDTH;
  canvas.width = WIDTH * scale;
  canvas.height = HEIGHT * scale;
  ctx.scale(scale, scale);
  const style = getComputedStyle(document.documentElement);
  const [ink, muted, blue] = ["--ink", "--muted", "--blue"].map(name => style.getPropertyValue(name));
  const type = Math.min(17, 11 * WIDTH / canvas.clientWidth);
  head = type * 2.5;
  pitch = (HEIGHT - head - type * 2.2) / panel.length;
  panel.forEach(([, cells], row) => {
    for (let column = 0; column < 20; column++) {
      if ("u-".includes(cells[column])) continue;
      const yes = cells[column] === "y", own = !pointed || pointed.row === row;
      ctx.fillStyle = yes ? blue : ink;
      ctx.globalAlpha = yes ? (own ? 1 : .3) : (pointed && own ? .3 : .09);
      ctx.fillRect(column * COLUMN, head + row * pitch, COLUMN - 3, pitch * .62);
    }
  });
  ctx.globalAlpha = 1;
  if (pointed) {
    ctx.strokeStyle = ink;
    ctx.lineWidth = .8;
    ctx.strokeRect(pointed.column * COLUMN - 1.4, head + pointed.row * pitch - 1.4, COLUMN - .2, pitch * .62 + 2.8);
  }
  ctx.font = type + 'px "Geist Mono", ui-monospace, Menlo, monospace';
  ctx.textBaseline = "middle";
  ctx.fillStyle = muted;
  for (let year = 0; year < 5; year++) ctx.fillText(2021 + year, year * 4 * COLUMN, HEIGHT - type * .7);
  const { row, column } = pointed || {}, status = pointed && panel[row][1][column];
  const value = { y: "yes", o: "other", n: "none found", u: "null", "-": "null" }[status] || "";
  const date = 2021 + Math.floor(column / 4) + "-" + ["03-31", "06-30", "09-30", "12-31"][column % 4];
  const subject = pointed ? panel[row][0] + "  " + date + "  " : "";
  // On a narrow screen a long company name takes the feature name's place.
  if (ctx.measureText("reported_destocking  " + subject + value).width < WIDTH - 3) {
    ctx.fillStyle = blue;
    ctx.fillText("reported_destocking", 0, type * .8);
  }
  ctx.textAlign = "right";
  ctx.fillStyle = status === "y" ? blue : muted;
  ctx.fillText(value, WIDTH - 3, type * .8);
  ctx.fillStyle = ink;
  ctx.fillText(subject, WIDTH - 3 - ctx.measureText(value).width, type * .8);
}
function point(event) {
  const box = canvas.getBoundingClientRect();
  const row = Math.floor(((event.clientY - box.top) / box.height * HEIGHT - head) / pitch);
  const column = Math.floor((event.clientX - box.left) / box.width * 20);
  const next = event.type !== "pointerleave" && panel[row] && column >= 0 && column < 20 ? { row, column } : null;
  if (next?.row === pointed?.row && next?.column === pointed?.column) return;
  pointed = next;
  draw();
}
canvas.addEventListener("pointermove", point);
canvas.addEventListener("pointerleave", point);
new ResizeObserver(draw).observe(canvas);
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", draw);
document.fonts.ready.then(draw);
