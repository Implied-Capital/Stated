// The app's page. Features: every feature definition, one feature's subjects and their latest values, and one
// subject's values over time, each opening to the evidence it rests on. Ask: questions, each answered by one
// read-only session, and their checked answers. Nothing here writes to the graph.
const state = { status: null, view: "features", coverage: [], feature: null, series: null,
                sort: { key: "subject", desc: false }, onlyNull: false, threads: [], thread: null, timer: null };
const $ = (id) => document.getElementById(id);
const api = async (path, body) => {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
};
const el = (tag, attrs = {}, children = []) => {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) key === "text" ? node.textContent = value : node.setAttribute(key, value);
  node.append(...children);
  return node;
};

const number = (value) => Number.isInteger(value) ? value.toLocaleString("en-US")
  : value.toLocaleString("en-US", { maximumFractionDigits: Math.abs(value) < 10 ? 2 : 1 });

// A value in the Variable's units: fractions read as percentages, everything else as a plain number.
const inUnits = (value, units) => (units === "share of revenue" || (units || "").startsWith("fraction")) ? `${number(value * 100)}%` : number(value);


// Against a feature value's date: when a cutoff first sees a piece of its evidence. Evidence seen only
// after that date, or never (a Source with no publication date), could not have been read on it.
function seenNote(seen, asOf) {
  if (!asOf || seen === "" || seen === undefined) return [];
  if (seen === null) return [el("span", { class: "seen late", text: "no publication date, so no cutoff sees it" })];
  return [el("span", { class: seen > asOf ? "seen late" : "seen muted", text: seen > asOf ? `seen from ${seen}, after ${asOf}` : `seen from ${seen}` })];
}

// Fetch a record into a container and draw it: text, what it rests on, and one hop of links, each of
// which opens in the same place. `trail` is the records opened before it, for the Back link. With `asOf`,
// the date of the feature value the trail started from, what the record rests on is checked against it.
async function openRecord(container, recordId, trail, asOf, reading = false) {
  container.replaceChildren(el("p", { class: "muted", text: "Loading…" }));
  let record;
  try { record = await api(`/api/records/${recordId}`); } catch (error) {
    return container.replaceChildren(el("p", { class: "muted", text: error.message }));
  }
  const attrs = record.attributes || {};
  const facts = [record.kind, attrs.basis, attrs.status, attrs.key && `key ${attrs.key}`,
                 attrs.value !== undefined && `value ${JSON.stringify(attrs.value)}`, attrs.formula && `formula ${attrs.formula}`,
                 record.layer && `${record.layer} layer`, record.author_id].filter(Boolean).join(" · ");
  const nodes = [el("p", { text: record.text })];
  if (!reading) nodes.push(el("p", { class: "muted", text: facts }));
  for (const citation of record.citations || []) {
    const text = citation.title || "Source";
    const label = /^https?:\/\//i.test(citation.url)
      ? el("a", { text, href: citation.url, target: "_blank", rel: "noopener noreferrer" })
      : el("span", { text });
    // Render filing section headings as text, keeping the entire quoted passage in place.
    const passage = reading ? citation.quote.trimEnd().split(/^#{1,6} (.+)$/gm)
      .map((part, i) => i % 2 ? el("strong", { text: part }) : part) : [citation.quote];
    nodes.push(el("blockquote", {}, [el("p", {}, passage),
      el("small", {}, [label, ...seenNote(citation.seen_from, asOf)])]));
  }
  if (!reading && record.connections?.length) nodes.push(el("ul", { class: "links" }, record.connections.map((c) => {
    const chip = el("button", { type: "button", text: `${c.record.kind}: ${c.record.text}` });
    chip.onclick = () => openRecord(container, c.record.id, [...trail, record], asOf);
    // Only what the record rests on (its outgoing links) is checked; later records may point back at it.
    const seen = c.direction === "out" ? seenNote(c.record.seen_from, asOf) : [];
    return el("li", {}, [el("span", { class: "muted", text: c.direction === "out" ? `${c.relation} →` : `← ${c.relation}` }),
                         seen.length ? el("div", { class: "target" }, [chip, ...seen]) : chip]);
  })));
  if (trail.length) {
    const back = el("button", { type: "button", class: "back", text: `Back to ${trail[trail.length - 1].kind}` });
    back.onclick = () => openRecord(container, trail[trail.length - 1].id, trail.slice(0, -1), asOf);
    nodes.unshift(back);
  }
  container.replaceChildren(...nodes);
}


// Features, read-only: every definition in the workspace, then one feature with its subjects' latest values.
const TYPES = { number: "Number", count: "Count", boolean: "Yes or no", category: "Category", date: "Date" };
const EVERY = { day: "Every day", weekday: "Every weekday", week: "Every week", month: "Every month", quarter: "Every quarter" };
const schedule = (d) => d.formula ? "Computed from other features" : d.every ? `${EVERY[d.every]} from ${d.start}` : "No schedule";
const plural = (n, word) => `${number(n)} ${word}${n === 1 ? "" : "s"}`;

// A value as the reader should see it: fractions as percentages, yes or no, and null marked as unknown.
function shown(value, units) {
  if (value === null || value === undefined) return el("span", { class: "muted", text: "null" });
  const text = typeof value === "boolean" ? (value ? "Yes" : "No") : typeof value === "number" ? inUnits(value, units)
    : Array.isArray(value) ? JSON.stringify(value) : String(value);
  return el("span", { text });
}

function grid(head, rows) {
  return el("div", { class: "scroll" }, [el("table", { class: "grid" }, [el("thead", {}, [el("tr", {}, head)]), el("tbody", {}, rows)])]);
}

// The distribution is over all recorded observations at this cutoff, before filtering or paging.
function distribution(d, values) {
  const strip = el("div", { class: "distribution" });
  if (!values.length) return el("span", { class: "muted", text: "No known values" });
  if (values.some(Array.isArray)) return el("span", { class: "muted", text: "Multiple periods per reading" });
  const stat = (name, value) => strip.append(el("span", {}, [
    el("span", { class: "muted", text: name + " " }), value
  ]));
  if (d.type === "boolean" || d.type === "category") {
    const counts = new Map();
    for (const v of values) counts.set(v, (counts.get(v) || 0) + 1);
    for (const v of d.categories || [true, false]) {
      const count = counts.get(v) || 0;
      stat(shown(v).textContent, `${number(count)} (${number(100 * count / values.length)}%)`);
    }
    return strip;
  }
  if (d.type === "date") {
    values.sort();
    stat("Earliest", values[0]);
    stat("Latest", values.at(-1));
    return strip;
  }
  values.sort((a, b) => a - b);
  const low = values[0], high = values.at(-1);
  if (low === high) {
    stat("Value", shown(low, d.units));
    return strip;
  }
  // Match pandas' linear quantiles even when one extreme reading dominates the range.
  const quantile = p => {
    const index = (values.length - 1) * p, left = values[Math.floor(index)], right = values[Math.ceil(index)];
    return shown(left + (right - left) * (index % 1), d.units);
  };
  stat("Min", shown(low, d.units));
  if (values.length >= 4) stat("P25", quantile(0.25));
  stat("Median", quantile(0.5));
  if (values.length >= 4) stat("P75", quantile(0.75));
  stat("Max", shown(high, d.units));
  return strip;
}

function renderReview(panel) {
  const { definition: d, rows, dates } = panel;
  const instructions = el("p", { text: d.instructions });
  const node = el("div", { class: "features review" }, [
    el("h1", { text: featureName(d) }),
    d.instructions.length > 400 ? el("details", {}, [el("summary", { text: "Reading instructions" }), instructions]) : instructions,
    el("p", { class: "muted", text: [
      TYPES[d.type], d.units, panel.scoped ? "Last run" : "All saved readings",
      plural(rows.length, "subject"), plural(dates.length, "cutoff"), `Defined ${d.written_at.slice(0, 10)}`
    ].filter(Boolean).join(" · ") })
  ]);
  if (!dates.length) {
    node.append(el("p", { text: "No saved readings. Run this feature in Python to review its values." }));
    return node;
  }
  const table = el("div"), evidence = el("section", { class: "reading", "aria-live": "polite" });
  const search = el("input", { type: "search", value: panel.search, "aria-label": "Find company",
                               placeholder: "Company or CIK" });
  const cutoff = el("select", { "aria-label": "As of" }, dates.map(day => el("option", { text: day })));
  const coverage = el("span"), stats = el("div");
  const summary = el("div", { class: "summary" }, [el("label", {}, ["As of ", cutoff]), coverage, stats]);
  const filter = el("select", { "aria-label": "Filter companies" }, [
    new Option("All companies", ""), new Option("Known value", "known"),
    new Option("Unknown", "unknown"), new Option("No reading", "absent")
  ]);
  const periods = el("div", { class: "actions" });
  const pager = el("div", { class: "actions" });
  const width = 6, height = 25;

  function asOf(day, order = 0) {
    if (day !== panel.day) panel.filter = "";
    Object.assign(panel, { day, order, first: 0 });
    const index = dates.indexOf(day);
    if (index >= panel.end || index < panel.end - width) panel.end = Math.max(width, index + 1);
    draw();
  }
  cutoff.onchange = () => asOf(cutoff.value);
  filter.onchange = () => { panel.filter = filter.value; panel.first = 0; draw(); };

  function select(button, row, day) {
    const previous = table.querySelector('[aria-pressed="true"]');
    previous?.setAttribute("aria-pressed", "false");
    evidence.closest("tr")?.remove();
    panel.selected = null;
    if (previous === button) return;
    panel.selected = { company: row.id, day };
    button.setAttribute("aria-pressed", "true");
    const [value, id, origin] = row.cells[day];
    const body = el("div", { class: "evidence" });
    evidence.replaceChildren(el("div", { class: "actions" }, [
      el("strong", { text: row.name }), el("span", { text: day }), value === null ? "Unknown" : shown(value, d.units),
      mapButton("Full history", () => openSeries(d.id, row.id))
    ]));
    if (origin !== day) evidence.append(el("p", { class: "muted", text: `Confirmed unchanged from ${origin}.` }));
    evidence.append(body);
    const line = button.closest("tr");
    line.after(el("tr", {}, [el("td", { colspan: line.cells.length }, [evidence])]));
    openRecord(body, id, [], day, true).then(() => {
      if (body.isConnected && evidence.getBoundingClientRect().bottom > innerHeight) line.scrollIntoView();
    });
  }

  function draw(selected = null) {
    let reopen;
    panel.selected = null;
    const { day, order } = panel;
    const recorded = rows.filter(r => r.cells[day]);
    const values = recorded.map(r => r.cells[day][0]).filter(v => v !== null);
    const missing = recorded.length - values.length, absent = rows.length - recorded.length;
    cutoff.value = day;
    coverage.textContent = `Coverage ${number(values.length)} of ${number(recorded.length)} (${number(100 * values.length / recorded.length)}%)`
      + ` · ${number(missing)} unknown` + (absent ? ` · ${number(absent)} without a reading` : "");
    stats.replaceChildren(distribution(d, values));
    filter.hidden = !missing && !absent;
    filter.value = panel.filter || "";
    const query = panel.search.trim().toLowerCase();
    const visible = dates.slice(Math.max(0, panel.end - width), panel.end);
    const matching = rows.filter(r => {
      const cell = r.cells[day];
      const status = !cell ? "absent" : cell[0] === null ? "unknown" : "known";
      return (!panel.filter || panel.filter === status) && (!query || r.name.toLowerCase().includes(query) || r.cik?.includes(query));
    });
    // On sparse filing dates, bring the companies with observations into view first.
    const rank = r => r.cells[day] ? 0 : visible.some(date => r.cells[date]) ? 1 : 2;
    if (absent) matching.sort((a, b) => rank(a) - rank(b));
    if (order) matching.sort((a, b) => {
      const x = a.cells[day]?.[0], y = b.cells[day]?.[0];
      if (x == null || y == null) return Number(x == null) - Number(y == null);
      if (Array.isArray(x) || Array.isArray(y)) return order * JSON.stringify(x).localeCompare(JSON.stringify(y));
      return order * (typeof x === "string" ? x.localeCompare(y) : x - y);
    });
    const shift = direction => {
      panel.end = Math.max(width, Math.min(dates.length, panel.end + direction * width));
      asOf(dates[panel.end - 1]);
    };
    periods.replaceChildren(el("span", { class: "muted", text: "Click a value for evidence" }));
    if (panel.end > width) periods.append(mapButton("← Earlier", () => shift(-1)));
    if (panel.end < dates.length) periods.append(mapButton("Later →", () => shift(1)));
    if (panel.first >= matching.length) panel.first = 0;
    const page = matching.slice(panel.first, panel.first + height);
    const head = visible.map(date => {
      const active = day === date, sorted = active && order;
      const button = mapButton(date + (sorted ? order > 0 ? " ↑" : " ↓" : ""),
        () => asOf(date, sorted ? -order : -1));
      button.title = "Inspect this cutoff and sort by value";
      return el("th", { class: active ? "num active" : "num",
        "aria-sort": sorted ? order > 0 ? "ascending" : "descending" : "none" }, [button]);
    });
    table.replaceChildren(grid([el("th", {}, [mapButton("Company", () => asOf(day))]), ...head],
      page.map(row => el("tr", {}, [
        el("td", {}, [mapButton(row.name, () => openSeries(d.id, row.id))]),
        ...visible.map(day => {
          const cell = row.cells[day];
          if (!cell) return el("td", { class: "num muted", text: "—", title: "No saved reading" });
          const button = el("button", { type: "button", "aria-pressed": "false" },
            [cell[0] === null ? el("span", { text: "Unknown" }) : shown(cell[0], d.units)]);
          button.setAttribute("aria-label", `${row.name}, ${day}, ${button.textContent}`);
          button.onclick = () => select(button, row, day);
          if (row.id === selected?.company && day === selected.day) reopen = button.onclick;
          return el("td", { class: "num" }, [button]);
        })
      ]))));
    pager.replaceChildren();
    if (!page.length) pager.append(el("span", { text: "No matching companies." }));
    const move = n => { panel.first += n; draw(); summary.scrollIntoView(); };
    if (panel.first) pager.append(mapButton("Previous", () => move(-height)));
    if (matching.length > height) pager.append(el("span", { text: `${panel.first + 1}–${panel.first + page.length} of ${number(matching.length)}` }));
    if (panel.first + height < matching.length) pager.append(mapButton("Next", () => move(height)));
    evidence.replaceChildren();
    reopen?.();
  }
  search.oninput = () => { panel.search = search.value; panel.first = 0; draw(); };
  node.append(summary, el("div", { class: "actions" }, [search, filter, periods]), table, pager);
  draw(panel.selected);
  return node;
}

function renderFeatures(coverage) {
  const node = el("div", { class: "features" }, [el("h1", { text: "Your features" })]);
  const workspace = coverage.filter(f => !f.published), published = coverage.filter(f => f.published);
  const list = items => grid(["Feature", "Type", "Schedule", "Subjects", "Latest value"].map((name, i) =>
    el("th", { class: i === 3 ? "num" : "", text: name })), items.map(({ definition: d, subjects, latest }) => {
    const open = el("button", { type: "button", class: "link", text: d.key });
    open.onclick = () => d.author_id === "stated-python" ? openReview(d.id) : openFeature(d.id);
    return el("tr", {}, [el("td", {}, [open, ...(d.units ? [el("div", { class: "muted", text: d.units })] : [])]),
      el("td", { text: hasLines(d) ? "Breakdown" : TYPES[d.type] }), el("td", { text: schedule(d) }), el("td", { class: "num", text: number(subjects) }),
      el("td", { class: "date", text: latest || "—" })]);
  }));
  node.append(workspace.length ? list(workspace) : el("p", { class: "muted",
    text: "No features in this workspace yet. Run a feature in Python to see it here." }));
  if (published.length) node.append(el("h2", { class: "published", text: "Published features" }), list(published));
  return node;
}

// Sorting keeps nulls last whichever way it runs, so the values that are there stay together.
const SUBJECT_COLUMNS = [["subject", "Subject"], ["value", "Value"], ["as_of", "Changed"], ["checked", "Checked"], ["values", "Values"]];
function sortedSubjects(subjects) {
  const { key, desc } = state.sort;
  const known = subjects.filter((s) => s[key] !== null), unknown = subjects.filter((s) => s[key] === null);
  known.sort((a, b) => {
    const x = a[key], y = b[key];
    const order = typeof x === "string" && typeof y === "string" ? x.localeCompare(y) : Number(x) - Number(y);
    return desc ? -order : order;
  });
  return [...known, ...unknown];
}

const hasLines = d => d.type === "number" && d.categories;
const businessMix = d => hasLines(d) && d.key === "business_mix" && d.units === "share of revenue";
const featureName = d => businessMix(d) ? "Business mix" : d.key;
const lineName = name => (name.charAt(0).toUpperCase() + name.slice(1).replaceAll("_", " "))
  .replace(/\b(hvac|otc|reit|tv)\b/gi, abbreviation => abbreviation.toUpperCase());

function renderFeature(found) {
  const d = found.definition, mix = businessMix(d), written = d.written_at.slice(0, 10);
  const values = found.subjects.reduce((sum, s) => sum + s.values, 0);
  const node = el("div", { class: "features" }, [el("h1", { text: featureName(d) })]);
  if (mix) node.append(el("p", { text: "Estimated share of each company’s revenue by business line, based on the latest annual report available at the date shown." }));
  const companies = found.subjects.length === 1 ? "1 company" : number(found.subjects.length) + " companies";
  const facts = [mix ? d.key : d.units, companies, plural(values, "reading")];
  node.append(el("p", { class: "muted", text: facts.filter(Boolean).join(" · ") }));
  const definition = el("details", { class: "definition" }, [
    el("summary", { text: "Feature definition" }),
    el("p", { class: "muted", text: [TYPES[d.type], d.units, schedule(d), `Defined by ${d.author_id} on ${written}`].filter(Boolean).join(" · ") })
  ]);
  if (found.in_sample) {
    const count = found.in_sample === values ? "All readings fall" : found.in_sample === 1 ? "One reading falls" : number(found.in_sample) + " readings fall";
    definition.append(el("p", { text: `${count} on or before the definition date and may reflect hindsight.` }));
  }
  if (found.due !== null) definition.append(el("p", { text: `${plural(found.due, "date")} due for companies with readings.` }));
  if (d.categories) definition.append(el("details", {}, [el("summary", { text: `${d.categories.length} categories` }),
    el("p", { text: d.categories.join(", ") })]));
  if (d.min !== null || d.max !== null) definition.append(el("p", { text: `Range ${d.min ?? "…"} to ${d.max ?? "…"}` }));
  definition.append(el("p", { text: d.instructions }));
  if (d.formula) definition.append(el("p", { text: d.formula }));
  node.append(definition);
  if (d.replaced_by) node.append(mapButton("Open the current definition", () => openFeature(d.replaced_by)));
  if (found.earlier.length) node.append(el("details", { class: "earlier" }, [
    el("summary", { text: `${plural(found.earlier.length, "earlier definition")} of ${d.key}` }),
    ...found.earlier.map(e => el("div", { class: "piece" }, [
      mapButton(`Written ${e.written_at.slice(0, 10)}`, () => openFeature(e.id)), el("p", { text: e.instructions })]))
  ]));
  if (!found.subjects.length) return node.append(el("p", { class: "muted", text: "No saved readings yet." })), node;

  const search = el("input", { type: "search", value: found.search, "aria-label": "Find company",
    placeholder: mix ? "Company or business line" : "Company" });
  const controls = el("div", { class: "browse" }, [search]);
  const table = el("div"), pager = el("div", { class: "browse" });
  if (!hasLines(d)) controls.append(mapButton("Review by date", () => openReview(d.id)));
  if (found.subjects.some(s => s.value === null)) {
    const only = el("input", { type: "checkbox" });
    only.checked = state.onlyNull;
    only.onchange = () => { state.onlyNull = only.checked; found.first = 0; draw(); };
    controls.append(el("label", { class: "filter" }, [only, "Only unknown"]));
  }
  const limit = 25;
  function draw() {
    const query = found.search.trim().toLowerCase().replaceAll("_", " ");
    const matches = sortedSubjects(found.subjects.filter(s => {
      if (state.onlyNull && s.value !== null) return false;
      return !query || s.subject.toLowerCase().includes(query) ||
        Object.keys(s.breakdown || {}).some(name => lineName(name).toLowerCase().includes(query));
    }));
    const columns = hasLines(d) ? [["subject", "Company"], ["lines", mix ? "Revenue by business line" : "Breakdown"],
      ["checked", "As of"]] : SUBJECT_COLUMNS;
    const head = columns.map(([key, name]) => {
      if (key === "lines") return el("th", { text: name });
      const sorted = state.sort.key === key;
      const button = el("button", { type: "button", text: name + (sorted ? (state.sort.desc ? " ↓" : " ↑") : "") });
      button.onclick = () => { state.sort = { key, desc: sorted ? !state.sort.desc : false }; found.first = 0; draw(); };
      return el("th", { class: key === "values" ? "num" : "", "aria-sort": sorted ? (state.sort.desc ? "descending" : "ascending") : "none" }, [button]);
    });
    if (found.first >= matches.length) found.first = 0;
    const rows = matches.slice(found.first, found.first + limit).map(s => {
      const company = el("td", {}, [mapButton(s.subject, () => openSeries(d.id, s.subject_id))]);
      const checked = el("td", { class: "date", text: s.checked });
      if (!s.breakdown) return el("tr", {}, [company, el("td", {}, [shown(s.value, d.units)]),
        el("td", { class: "date", text: s.as_of }), checked, el("td", { class: "num", text: number(s.values) })]);
      const lines = Object.entries(s.breakdown).sort((a, b) => b[1] - a[1]).map(([name, value]) =>
        el("div", { class: "line" }, [lineName(name), shown(value, d.units)]));
      return el("tr", {}, [company, el("td", { class: "breakdown" }, lines.length ? lines :
        [s.value === null ? "Unknown" : "No lines reported"]), checked]);
    });
    table.replaceChildren(grid(head, rows));
    const move = n => { found.first += n; draw(); controls.scrollIntoView(); };
    pager.replaceChildren();
    if (!rows.length) pager.append("No matching companies.");
    if (found.first) pager.append(mapButton("Previous", () => move(-limit)));
    if (matches.length > limit) pager.append(`${number(found.first + 1)}–${number(found.first + rows.length)} of ${number(matches.length)}`);
    if (found.first + limit < matches.length) pager.append(mapButton("Next", () => move(limit)));
  }
  search.oninput = () => { found.search = search.value; found.first = 0; draw(); };
  node.append(controls, table, pager);
  draw();
  return node;
}

// One subject's values over time as a step chart: each value holds until the next. Numbers and counts
// share a scale (the definition's bounds when it has them); yes/no and categories are lanes. A null leaves a
// gap. Dates up to the day the instructions were written are shaded, and checks are ticks along the axis.
function seriesChart(series) {
  const d = series.definition, byDate = new Map(series.points.map((p) => [p.as_of, p.value]));
  const points = [...byDate].map(([day, value]) => ({ day, value }));
  if (!points.length || points.some((p) => Array.isArray(p.value))) return null;
  const time = (day) => Date.parse(`${day}T00:00:00Z`);
  const start = time(points[0].day), end = Math.max(time(points[points.length - 1].day), ...series.checks.map(time));
  const span = Math.max(end - start, 30 * 864e5), from = start - span * 0.02, to = start + span * 1.04;
  const W = 760, H = 220, L = 96, R = 8, T = 12, B = 30;
  const x = (day) => L + (time(day) - from) / (to - from) * (W - L - R);
  const lanes = d.type === "boolean" ? [true, false] : d.type === "category" ? d.categories : null;
  let y, labels;
  if (lanes) {
    y = (v) => T + (lanes.indexOf(v) + 0.5) / lanes.length * (H - T - B);
    labels = lanes.map((v) => [y(v), v === true ? "Yes" : v === false ? "No" : v]);
  } else {
    const known = points.map((p) => p.value).filter((v) => v !== null);
    let [low, high] = known.length ? [Math.min(...known), Math.max(...known)] : [d.min ?? 0, d.max ?? 1];
    const pad = (high - low) * 0.15 || Math.abs(high) * 0.1 || 1;
    [low, high] = [Math.max(low - pad, d.min ?? -Infinity), Math.min(high + pad, d.max ?? Infinity)];
    y = (v) => T + (high - v) / (high - low) * (H - T - B);
    labels = [[y(high), inUnits(high, d.units)], [y(low), inUnits(low, d.units)]];
  }
  const ns = "http://www.w3.org/2000/svg";
  const svg = (tag, attrs, text) => {
    const node = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const chart = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "series", role: "img",
                             "aria-label": `${d.key} of ${series.subject} from ${points[0].day}` });
  const written = d.written_at.slice(0, 10);
  if (time(written) >= from) chart.append(svg("rect", { x: L, y: T, width: Math.min(x(written), W - R) - L, height: H - T - B, class: "sample" }));
  for (const [at, text] of labels) {
    chart.append(svg("line", { x1: L, x2: W - R, y1: at, y2: at, class: "grid" }), svg("text", { x: L - 10, y: at + 4, "text-anchor": "end" }, text));
  }
  const last = new Date(end).toISOString().slice(0, 10);
  points.forEach((p, i) => {
    if (p.value === null) return;
    const until = i + 1 < points.length ? points[i + 1].day : last;
    chart.append(svg("line", { x1: x(p.day), x2: x(until), y1: y(p.value), y2: y(p.value), class: "step" }));
    const next = points[i + 1];
    if (next && next.value !== null) chart.append(svg("line", { x1: x(next.day), x2: x(next.day), y1: y(p.value), y2: y(next.value), class: "step" }));
    chart.append(svg("circle", { cx: x(p.day), cy: y(p.value), r: 3.5 }));
  });
  for (const p of points) if (p.value === null) chart.append(svg("text", { x: x(p.day), y: H - B - 6, class: "null" }, "null"));
  for (const day of series.checks) chart.append(svg("line", { x1: x(day), x2: x(day), y1: H - B, y2: H - B + 5, class: "check" }));
  chart.append(svg("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, class: "axis" }),
               svg("text", { x: x(points[0].day), y: H - 6 }, points[0].day),
               svg("text", { x: W - R, y: H - 6, "text-anchor": "end" }, last));
  return chart;
}

function renderSeries(series) {
  const d = series.definition, written = d.written_at.slice(0, 10);
  const node = el("div", { class: "features" }, [el("h1", { text: series.subject }),
    el("p", { class: "muted", text: [d.key, TYPES[d.type], d.units, `${plural(series.points.length, "value")}`,
                                     `${plural(series.checks.length, "check")}`].filter(Boolean).join(" · ") })]);
  const chart = hasLines(d) ? null : seriesChart(series);
  if (chart) node.append(el("figure", { class: "series" }, [chart, el("figcaption", { text:
    `Shaded: dated on or before ${written}, the day the instructions were written. Ticks: dates a check found the value unchanged.` })]));
  else if (!hasLines(d) && series.points.length) node.append(el("p", { class: "muted", text: "Values over several periods are listed below, not drawn." }));
  if (series.members.length) {
    node.append(el("h2", { text: businessMix(d) ? "Revenue by business line" : `Members standing (${series.members.length})` }));
    node.append(el("div", { class: "changes" }, series.members.map((m) => {
      const body = el("div", { class: "record evidence" });
      const details = el("details", {}, [el("summary", {}, [el("span", { text: m.member ? lineName(m.member) : m.other || m.kind }),
        shown(m.value, m.units || d.units), el("span", { class: "muted", text: `since ${m.as_of}` })]), body]);
      details.ontoggle = () => { if (details.open && !body.hasChildNodes()) openRecord(body, m.id, [], m.as_of); };
      return details;
    })));
  }
  node.append(el("h2", { text: hasLines(d) ? "Total allocated by date" : "Changes, latest first" }));
  node.append(el("div", { class: "changes" }, [...series.points].reverse().map((p) => {
    const body = el("div", { class: "record evidence" });
    const details = el("details", {}, [el("summary", {}, [el("span", { class: "date", text: p.as_of }), shown(p.value, d.units),
      el("span", { class: "muted", text: p.author_id }), ...(p.in_sample ? [el("span", { class: "tag", text: "in-sample" })] : [])]), body]);
    details.ontoggle = () => { if (details.open && !body.hasChildNodes()) openRecord(body, p.id, [], p.as_of); };
    return details;
  })));
  return node;
}

// Navigation entries identify a read. Keep table controls and scroll positions in this tab,
// never the filing data, answers or a request to submit a question.
const positions = new Map();
let currentPage;
history.scrollRestoration = "manual";

const openFeatures = () => navigate({ view: "features" });
const openFeature = feature => navigate({ view: "feature", feature });
const openReview = feature => navigate({ view: "review", feature });
const openSeries = (feature, subject) => navigate({ view: "series", feature, subject,
  fromTable: ["feature", "review"].includes(state.view) });
const openAsk = () => navigate({ view: "ask" });
const openThread = thread => navigate({ view: "thread", thread });
const loadMap = (query, date, path) => navigate({ view: "map", query, date, path });
const openMap = () => loadMap(mapState.query, mapState.date, mapState.history);
const openFactors = (trial = null, date = null) => navigate({ view: "factors", trial, date });
const openRisk = (report = null, date = null, horizon = "1", security = null, pair = null) =>
  navigate({ view: "risk", trial: report?.id, date, horizon, security, pair });

function rememberPosition() {
  if (!currentPage || currentPage.loading) return;
  const position = { top: window.scrollY };
  if (state.view === "feature") {
    const { search, first } = state.feature;
    Object.assign(position, { search, first, sort: state.sort, onlyNull: state.onlyNull });
  } else if (state.view === "review") {
    const { search, first, end, day, filter, order, selected } = state.review;
    Object.assign(position, { search, first, end, day, filter, order, selected });
  }
  positions.set(currentPage.id, position);
}

async function navigate(route, entry = null) {
  rememberPosition();
  clearTimeout(state.timer);
  const page = { id: entry?.id ?? crypto.randomUUID(), loading: true };
  if (!entry) {
    const destination = { route, id: page.id };
    if (!currentPage || (route.view === "features" && history.state?.route?.view === "features"))
      history.replaceState(destination, "", location.pathname);
    else history.pushState(destination, "", location.pathname);
  }
  currentPage = page;
  const saved = positions.get(page.id) || {};
  const { view, feature, subject, date, trial } = route;
  const url = "/api/features/" + encodeURIComponent(feature);
  // A slow response must not undo a later Back or Forward.
  const read = async path => {
    const data = await api(path);
    if (currentPage !== page) throw new Error("Page changed");
    return data;
  };
  try {
    if (view === "features") state.coverage = await read("/api/features");
    if (view === "feature") {
      const data = await read(url);
      state.feature = { ...data, first: saved.first || 0, search: saved.search || "" };
      state.sort = saved.sort || { key: "subject", desc: false };
      state.onlyNull = !!saved.onlyNull;
    }
    if (view === "review") {
      const data = await read(url + "/readings");
      state.review = { ...data, end: data.dates.length, day: data.dates.at(-1), first: 0, search: "", order: 0 };
      if (data.dates.includes(saved.day)) Object.assign(state.review, saved, { end: Math.min(data.dates.length, saved.end) });
    }
    if (view === "series") state.series = await read(url + "/subjects/" + encodeURIComponent(subject));
    if (view === "ask") state.threads = await read("/api/threads");
    if (view === "thread") showThread(await read("/api/threads/" + encodeURIComponent(route.thread)));
    if (view === "map") {
      const params = new URLSearchParams({ date, q: route.query, id: route.path.at(-1) || "" });
      Object.assign(mapState, { date, query: route.query, history: route.path, result: null });
      state.view = view;
      render();
      mapState.result = await read("/api/map?" + params);
    }
    if (view === "factors") {
      if (!trial || !trials.summaries.length) trials.summaries = await read("/api/factors");
      if (trial) {
        const params = new URLSearchParams({ trial });
        if (date) params.set("date", date);
        trials[date ? "rows" : "days"] = await read("/api/factors?" + params);
      }
      Object.assign(trials, { selected: trial, date });
    }
    if (view === "risk") {
      if (!trial || !risk.summaries.length) risk.summaries = await read("/api/risk");
      const selected = risk.summaries.find(item => item.id === trial);
      if (selected) {
        const close = date ?? selected.dates.at(-2) ?? selected.dates[0];
        const params = new URLSearchParams({ trial, date: close, horizon: route.horizon });
        const data = await read("/api/risk?" + params);
        Object.assign(risk, { data, date: close, horizon: route.horizon, security: route.security, pair: route.pair });
      }
      risk.selected = selected;
    }
    if (view !== "thread") {
      state.view = view;
      render();
    }
    page.loading = false;
    window.scrollTo(0, saved.top || 0);
  } catch (error) {
    if (currentPage === page) $("view").replaceChildren(el("p", { text: error.message }), mapButton("All features", openFeatures));
  }
}
window.addEventListener("popstate", event => {
  if (event.state?.route) navigate(event.state.route, event.state);
});

const mapState = { date: new Date().toISOString().slice(0, 10), query: "", history: [], result: null };

function mapButton(label, action) {
  const button = el("button", { type: "button", class: "link", text: label });
  button.onclick = action;
  return button;
}

function mapPassage(citation) {
  const source = el("small", { text: [citation.form || citation.title, citation.published].filter(Boolean).join(" · ") });
  if (/^https?:\/\//i.test(citation.url || "")) source.append(" · ", el("a", {
    href: citation.url, target: "_blank", rel: "noopener noreferrer", text: "Original filing" }));
  if (citation.quote && !citation.local) source.append(" · Saved excerpt only");
  return el("blockquote", {}, [
    el("p", { text: citation.quote || "Source passage unavailable at this date." }), source]);
}

function mapTerms(disclosure) {
  const terms = [];
  const cash = disclosure.cash_per_share ?? disclosure.cash_usd_per_share;
  if (Number.isFinite(cash)) {
    const amount = cash.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 12 });
    terms.push([disclosure.currency, amount, "cash"].filter(Boolean).join(" "));
  }
  if (Number.isFinite(disclosure.shares_per_share)) {
    const shares = disclosure.shares_per_share.toLocaleString("en-US",
      { minimumFractionDigits: 3, maximumFractionDigits: 12 });
    terms.push(shares + " buyer shares");
  }
  return terms.length ? terms.join(" + ") + " per eligible target share" : "";
}

function mapClaim(item, company) {
  const incoming = item.subject_id !== company;
  const other = incoming ? item.subject_id : item.other_id;
  const name = incoming ? item.subject : item.other;
  const disclosure = item.disclosure || {};
  const unresolved = disclosure.named === false ? "Anonymous customer" : "Unresolved counterparty";
  const label = item.member ? item.member.replaceAll("_", " ") : [unresolved, disclosure.label].filter(Boolean).join(" · ");
  const link = other ? mapButton(name, () => loadMap(mapState.query, mapState.date, [...mapState.history, other]))
    : el("span", { text: label });
  const details = el("details", {}, [el("summary", { text: "Evidence and reading" }), el("p", { text: item.text })]);
  if (item.member) details.append(el("small", { text: "Member key · " + item.member }));
  if (Array.isArray(disclosure.channels) && disclosure.channels.length) {
    details.append(el("small", { text: "Sales channels · " + disclosure.channels.join(", ") }));
  }
  if (!item.citations.length) details.append(el("p", { class: "muted", text: "No passage attached." }));
  for (const citation of item.citations) details.append(mapPassage(citation));
  details.append(mapButton("Full feature history · all dates", () => openSeries(item.set, item.subject_id)));
  const units = item.kind === "business_mix" || item.units === "share of revenue" ? "fraction" : item.units;
  const deal = item.kind === "acquisition_target";
  const amount = item.value === null ? "Quantity unknown" : shown(item.value, units);
  if (disclosure.approximate && item.value !== null) amount.prepend("About ");
  const value = deal ? disclosure.status || "Status unknown" : amount;
  const kind = deal && incoming ? "buyer" : item.kind === "business_mix" ? "estimated share" : item.kind.replaceAll("_", " ");
  const line = el("div", { class: "claim-line" }, [link, value,
    el("span", { class: "muted", text: [kind, disclosure.period, item.as_of].filter(Boolean).join(" · ") })]);
  const claim = el("article", { class: "claim" }, [line]);
  if (deal) {
    const announced = disclosure.announced && "Announced " + disclosure.announced;
    claim.append(el("p", { text: [announced, mapTerms(disclosure) || "Terms unknown"].filter(Boolean).join(" · ") }));
  }
  claim.append(details);
  return claim;
}

function acquisitionFiling(item) {
  const events = { agreement: "Agreement", offer: "Offer", change: "Terms changed",
    ended: "Deal ended", completed: "Deal closed" };
  const buyer = item.acquirer || "Unknown buyer", target = item.target || "Unknown target";
  const title = [item.accepted.slice(0, 10), events[item.event], buyer + " → " + target].join(" · ");
  const details = el("details", { class: "claim" }, [el("summary", { text: title })]);
  const terms = [];
  if (Number.isFinite(item.cash_per_share)) terms.push("$" + item.cash_per_share + " cash");
  if (Number.isFinite(item.exchange_ratio)) terms.push(item.exchange_ratio + " buyer shares");
  if (Number.isFinite(item.stock_value_per_share)) terms.push("$" + item.stock_value_per_share + " in stock");
  if (terms.length) details.append(el("p", { text: terms.join(item.choice ? " or " : " plus ") + " per target share" }));
  if (item.other) details.append(el("p", { text: item.other }));
  if (item.expected_close) details.append(el("p", { text: "Expected at filing · " + item.expected_close }));
  details.append(el("small", { text: "Filer role · " + (item.role === "none" ? "unclear" : item.role) +
    " · Available " + item.accepted }));
  for (const citation of item.citations) details.append(mapPassage(citation));
  return details;
}

function renderMap() {
  const { result, query, date, history } = mapState;
  const node = el("div", { class: "features map" });
  const search = el("input", { type: "search", placeholder: "Company, CIK or ticker", value: query,
                               required: "", "aria-label": "Company, CIK or ticker" });
  const cutoff = el("input", { type: "date", value: date, required: "", "aria-label": "As of" });
  const form = el("form", {}, [search, el("label", {}, ["As of ", cutoff]), el("button", { text: "Search" })]);
  form.onsubmit = (event) => { event.preventDefault(); loadMap(search.value.trim(), cutoff.value, []); };
  cutoff.onchange = () => {
    if (cutoff.validity.valid) loadMap(search.value.trim(), cutoff.value, search.value.trim() === query ? history : []);
  };
  node.append(form);
  if (history.length > 1) node.append(mapButton("Back to company", () => loadMap(query, date, history.slice(0, -1))));
  else if (history.length && query) node.append(mapButton("Back to results", () => loadMap(query, date, [])));
  else if (history.length) node.append(mapButton("Back to examples · " + mapState.examplesDate,
    () => loadMap("", mapState.examplesDate, [])));
  const note = (text) => node.append(el("p", { class: "muted", text }));
  if (!result) note("Reading the map…");
  else if (result.error) note(result.error);
  else {
    if (result.matches) {
      node.append(el("h1", { text: "Company map" }));
      if (!query) {
        note("Search for a company to see its business lines and counterparties on the selected date.");
        if (result.examples?.length) {
          node.append(el("h2", { text: "Explore a filing" }));
          note("Choose an example to open its date. Expand Evidence and reading to check the original passage.");
          const list = el("div", { class: "examples" });
          for (const sample of result.examples) {
            const button = mapButton("", () => {
              mapState.examplesDate = date;
              loadMap("", sample.date, [sample.id]);
            });
            button.append(el("strong", { text: sample.name }), el("span", { text: sample.topic }),
                          el("time", { datetime: sample.date, text: sample.date }));
            list.append(button);
          }
          node.append(list);
        }
      } else if (!result.matches.length) note("No matching company at this date.");
      for (const match of result.matches) {
        const label = [match.name, match.cik, match.ticker && `${match.ticker} on ${match.filed.slice(0, 10)}`];
        node.append(mapButton(label.filter(Boolean).join(" · "), () => loadMap(query, date, [match.id])));
      }
      if (result.more) note("Showing 50 results. Narrow the search with a name or CIK.");
    } else {
      node.append(el("h1", { text: result.name }));
      note([result.cik && "CIK " + result.cik, "As of " + date].filter(Boolean).join(" · "));
      const coverage = el("div", { class: "stats" });
      const labels = new Map([["customer_concentration", "Customers disclosed"],
        ["business_mix", "Revenue classified"], ["proposed_acquisitions", "Pending acquisitions"]]);
      for (const head of result.coverage) {
        const value = head.value === null ? "Unknown" : inUnits(head.value, head.feature === "business_mix" ? "fraction" : head.units);
        coverage.append(el("div", { class: "count" }, [
          el("span", { text: labels.get(head.feature) || head.feature.replaceAll("_", " ") }),
          el("b", { text: value }), el("span", { text: head.date })]));
      }
      if (result.coverage.length) node.append(coverage);
      if (!result.relationships.length) note("No standing relationships at this date.");
      for (const [title, test] of [["Business lines", (item) => item.kind === "business_mix"],
        ["Outgoing", (item) => item.kind !== "business_mix" && item.subject_id === result.id],
        ["Incoming", (item) => item.subject_id !== result.id]]) {
        const group = result.relationships.filter(test);
        if (group.length) node.append(el("h2", { text: title }), ...group.map((item) => mapClaim(item, result.id)));
      }
      if (result.more) note("Showing the first 200 relationships.");
      if (result.acquisitions?.length) {
        node.append(el("h2", { text: "Acquisition filings" }));
        note("Events reported by this company. Open a filing to see the terms and evidence.");
        node.append(...result.acquisitions.map(acquisitionFiling));
      }
      if (result.excerpts.length) {
        node.append(el("h2", { text: "Source excerpts" }));
        for (const excerpt of result.excerpts) {
          node.append(el("details", {}, [el("summary", { text: excerpt.title }), mapPassage(excerpt)]));
        }
      }
    }
  }
  return node;
}

// Ask. An answer document as the check resolved it: a title, a body whose [n] markers point at the sources
// list, the blocks, and the sources, each opening to the record or document it names.
const escape = (text) => text.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const SHADES = ["#1A1A1A", "#6B6B6B", "#A3A3A3", "#C9C9C9"];  // Parts in fixed order; the remainder is outlined.

// Text with [n] markers becomes paragraphs (split on blank lines) whose markers link to the sources list.
function cited(text, sources, anchor) {
  const node = el("div", { class: "prose" });
  for (const part of text.split(/\n\s*\n/).filter((p) => p.trim())) {
    const paragraph = el("p");
    paragraph.innerHTML = escape(part.trim()).replace(/\[(\d+)\]/g, (match, n) =>
      n >= 1 && n <= sources.length ? `<sup><a href="#${anchor}-${n}">${n}</a></sup>` : match);
    node.append(paragraph);
  }
  return node;
}

// Horizontal bars, one row per entry; several parts stack. Width is a share of `whole` when the chart
// has one, else of the largest row. Every segment carries its full label and value as a tooltip.
function renderChart(block) {
  const figure = el("figure", { class: "chart" + (block.lead ? " lead" : "") });
  const labels = [...new Set(block.rows.flatMap((row) => row.parts.map((part) => part.label)))];
  const totals = block.rows.map((row) => row.parts.reduce((sum, part) => sum + part.value, 0));
  const scale = block.whole || Math.max(...totals, 0) || 1;
  const plain = block.rows.every((row) => row.parts.length === 1);  // One bar per row: the row label names it.
  if (labels.length > 1 && !plain) figure.append(el("div", { class: "legend" }, labels.map((label, i) =>
    el("span", {}, [el("i", { style: `background:${SHADES[i % SHADES.length]}` }), el("span", { text: label })]))));
  const rows = el("div", { class: "rows" });
  block.rows.forEach((row, r) => {
    const bar = el("div", { class: "bar" });
    row.parts.forEach((part) => {
      const share = Math.max(0, part.value) / scale, shade = labels.indexOf(part.label) % SHADES.length;
      const segment = el("div", { class: "part", title: `${row.label} · ${part.label}: ${number(part.value)} ${block.unit}`,
        style: `width:${(share * 100).toFixed(2)}%;background:${SHADES[shade]};color:${shade < 2 ? "#FFFFFF" : "#1A1A1A"}` });
      if (share >= 0.07 && !(plain && !block.whole)) segment.append(el("span", { text: number(part.value) }));
      bar.append(segment);
    });
    const rest = block.whole ? block.whole - totals[r] : 0;
    if (rest > 0) bar.append(el("div", { class: "part rest", style: `width:${(rest / scale * 100).toFixed(2)}%`,
      title: `${row.label} · ${block.rest_label || "Rest"}: ${number(rest)} ${block.unit}` }, [el("span", { text: block.rest_label || "" })]));
    if (!block.whole) bar.append(el("b", { text: number(totals[r]) }));
    rows.append(el("span", { class: "label", text: row.label }), bar);
  });
  figure.append(rows, el("figcaption", { text: [block.caption, block.unit].filter(Boolean).join(" · ") }));
  return figure;
}

const flowNode = (spec, cls) => el("div", { class: `node ${cls}` }, [
  el("div", { class: "title", text: spec.label }),
  ...(spec.note ? [el("div", { class: "note", text: spec.note })] : []),
  ...(spec.items || []).map((item) => el("div", { class: "item", text: item }))]);

// A source on the left, parts stacked in proportion in the middle, and an optional destination on the
// right. Heights are shares of `whole`, or of the parts' sum when there is none.
function renderFlow(block) {
  const total = block.parts.reduce((sum, part) => sum + Math.max(0, part.value), 0);
  const scale = block.whole || total || 1, rest = block.whole ? block.whole - total : 0;
  const column = el("div", { class: "column" }, block.parts.map((part, i) => {
    const share = Math.max(0, part.value) / scale, shade = i % SHADES.length;
    return el("div", { class: "part", title: `${part.label}: ${number(part.value)} ${block.unit || ""}`,
      style: `flex-grow:${share.toFixed(4)};background:${SHADES[shade]};color:${shade < 2 ? "#FFFFFF" : "#1A1A1A"}` }, [
      el("span", { class: "name", text: part.label + (part.note && share >= 0.2 ? ` · ${part.note}` : "") }),
      el("b", { text: number(part.value) })]);
  }));
  if (rest > 0) column.append(el("div", { class: "part rest", style: `flex-grow:${(rest / scale).toFixed(4)}`,
    title: `${block.rest_label || "Rest"}: ${number(rest)} ${block.unit || ""}` },
    [el("span", { class: "name", text: block.rest_label || "" }), el("b", { text: number(rest) })]));
  const lanes = el("div", { class: "lanes" }, [flowNode(block.from, "from"), el("div", { class: "link" }), column]);
  if (block.to) lanes.append(el("div", { class: "link dashed" }), flowNode(block.to, "to"));
  return el("figure", { class: "flow" + (block.lead ? " lead" : "") }, [
    lanes, el("figcaption", { text: [block.caption, block.unit].filter(Boolean).join(" · ") })]);
}

// The name a source goes by: the document a quote is from, else the start of the record's own text.
const sourceName = (source) => (source.cited && source.cited.title) || source.text || `${source.kind} ${source.record.slice(0, 8)}`;

function renderBlock(block, sources, anchor) {
  if (block.type === "text") return cited(block.text, sources, anchor);
  if (block.type === "chart") return renderChart(block);
  if (block.type === "flow") return renderFlow(block);
  const source = sources[block.source - 1];
  return el("blockquote", {}, [el("p", { text: `“${source.quote}”` }), el("small", { text: `${block.source} · ${sourceName(source)}` })]);
}

// A source entry: what it is, opening to the record itself, and under it the words quoted from it.
function renderSource(source, i, anchor) {
  const name = sourceName(source), body = el("div", { class: "evidence" });
  const details = el("details", {}, [el("summary", { text: name.length > 150 ? name.slice(0, 149) + "…" : name }), body]);
  details.ontoggle = () => { if (details.open && !body.hasChildNodes()) openRecord(body, source.record, []); };
  return el("li", { id: `${anchor}-${i + 1}` }, [details, ...(source.quote ? [el("q", { text: source.quote })] : [])]);
}

function renderAnswer(answer, anchor) {
  const sources = answer.sources || [];
  const node = el("div", { class: "answer" }, [el("h2", { text: answer.title }), cited(answer.body, sources, anchor)]);
  for (const block of answer.blocks || []) node.append(renderBlock(block, sources, anchor));
  if (sources.length) node.append(el("ol", { class: "sources" }, sources.map((source, i) => renderSource(source, i, anchor))));
  return node;
}

const minutes = (effort) => `${effort} minute${effort === 1 ? "" : "s"}`;
const elapsed = (turn) => {
  const seconds = Math.max(0, Math.round((Date.now() - Date.parse(turn.started_at)) / 1000));
  return `Answering · ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} of about ${minutes(turn.effort)}`;
};

// The question box: the question, an optional cutoff date, and how long the session may take. `threadId`
// makes it a follow-up; `asOf` is the cutoff the box starts with.
function composer(threadId, asOf) {
  const ask = (state.status || {}).ask || {};
  if (!ask.harness) return el("p", { class: "muted", text: "This app was started without an agent, so it shows earlier answers and takes no question." });
  const question = el("textarea", { rows: "3", placeholder: threadId ? "Ask a follow-up" : "Ask a question", "aria-label": "Question" });
  const date = el("input", { type: "date", "aria-label": "As of", ...(asOf ? { value: asOf } : {}) });
  const effort = el("select", { "aria-label": "Time" }, (ask.efforts || []).map((n) =>
    el("option", { value: String(n), text: minutes(n), ...(n === ask.default_effort ? { selected: "" } : {}) })));
  const send = el("button", { type: "submit", text: "Ask" }), problem = el("p", { class: "late" });
  const form = el("form", { class: "composer" }, [question, el("div", { class: "options" }, [
    el("label", {}, [el("span", { text: "As of" }), date]), el("label", {}, [el("span", { text: "Time" }), effort]), send]), problem]);
  if (threadId) form.append(el("p", { class: "muted",
    text: "Follow-ups use earlier answers from this thread with the same As of date. Leave it blank to use only undated turns." }));
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (!question.value.trim()) return;
    send.disabled = true;
    try {
      const page = currentPage;
      const thread = await api(threadId ? `/api/threads/${threadId}/turns` : "/api/threads",
                               { question: question.value, effort: Number(effort.value), as_of: date.value || null });
      if (page !== currentPage) return;
      if (threadId) showThread(thread);
      else openThread(thread.id);
    } catch (error) { problem.textContent = error.message; send.disabled = false; }
  };
  return form;
}

// What the session that answers may do, said where the question is typed.
function terms() {
  const ask = (state.status || {}).ask || {};
  if (!ask.harness) return [];
  const lines = [`One session of ${ask.harness} answers from the graph and its documents. It only reads: it writes nothing and does not use the web. With a date, it sees what could be seen on that date.`];
  if (ask.service) lines.push(`Filings are read and searched through ${ask.service}, which logs the questions searched.`);
  return lines.map((text) => el("p", { class: "muted", text }));
}

function renderAsk(threads) {
  const node = el("div", { class: "features ask" }, [el("h1", { text: "Ask" }), composer(null, null), ...terms()]);
  if (threads.length) node.append(el("h2", { text: "Asked before" }), el("ul", { class: "threads" }, threads.map((thread) => {
    const open = el("button", { type: "button", class: "link", text: thread.title });
    open.onclick = () => openThread(thread.id);
    return el("li", {}, [open, el("span", { class: "muted", text: thread.created_at.slice(0, 10) })]);
  })));
  return node;
}

function renderThread(thread) {
  const back = el("button", { type: "button", class: "link", text: "All questions" });
  back.onclick = openAsk;
  const node = el("div", { class: "features ask" }, [back]);
  for (const turn of thread.turns) {
    const facts = [turn.as_of ? `As of ${turn.as_of}` : "Everything held", minutes(turn.effort), thread.harness].join(" · ");
    node.append(el("section", { class: "turn" }, [el("h1", { text: turn.question }), el("p", { class: "muted", text: facts }),
      turn.status === "running" ? el("p", { class: "running", "data-turn": String(turn.id), text: elapsed(turn) })
      : turn.answer ? renderAnswer(turn.answer, `source-${turn.id}`) : el("p", { class: "late", text: turn.error || "No answer." })]));
  }
  const last = thread.turns[thread.turns.length - 1];
  if (!last || last.status !== "running") node.append(composer(thread.id, last ? last.as_of : null));
  return node;
}

// Show a thread and, while its last question is being answered, look again every two seconds: the clock is
// updated in place and the page is drawn again only when the answer arrives, so nothing the reader opened closes.
function showThread(thread) {
  clearTimeout(state.timer);
  Object.assign(state, { view: "thread", thread });
  render();
  const page = currentPage;
  const running = thread.turns.filter((turn) => turn.status === "running");
  if (!running.length) return;
  state.timer = setTimeout(async function poll() {
    if (state.view !== "thread" || state.thread.id !== thread.id) return;
    let found;
    try { found = await api(`/api/threads/${thread.id}`); } catch (error) { return; }
    if (currentPage !== page) return;
    if (found.turns.some((turn) => turn.status === "running")) {
      for (const turn of running) {
        const clock = document.querySelector(`[data-turn="${turn.id}"]`);
        if (clock) clock.textContent = elapsed(turn);
      }
      state.timer = setTimeout(poll, 2000);
    } else showThread(found);
  }, 2000);
}

const trials = { summaries: [], selected: null, days: [], date: null, rows: [] };

function trialTable(columns, rows) {
  const body = el("tbody");
  for (const row of rows) {
    body.append(el("tr", {}, row.map(value => el("td", {}, [value ?? "—"]))));
  }
  return el("div", { class: "scroll" }, [el("table", { class: "grid" }, [
    el("thead", {}, [el("tr", {}, columns.map(text => el("th", { text })))]), body])]);
}

function renderFactors() {
  const node = el("div", { class: "features" });
  const note = text => node.append(el("p", { class: "muted", text }));
  const percent = n => n == null ? null : (n * 100).toFixed(3) + "%";
  const report = trials.summaries.find(item => item.id === trials.selected);
  if (report) node.append(mapButton("All trials", () => openFactors()));
  if (!report) {
    node.append(el("h1", { text: "Factor trials" }));
    note("Estimates from supplied returns. Open a trial to inspect failures and evidence.");
    if (!trials.summaries.length) note("No saved trials for this database. Save a trial with stated.factor_reports.run in Python.");
    else node.append(trialTable(["Feature", "Saved UTC", "Prior trials", "Status", "Failed days", "Baseline"],
      trials.summaries.map(item => [mapButton(item.feature || item.id.slice(0, 8), () => openFactors(item.id)),
        item.created.slice(0, 19).replace("T", " "), item.prior_trials, item.status, item.failed_days,
        item.plan.experiment.residual_returns ? "Residuals" : plural(item.plan.experiment.controls.length, "control")])));
    return node;
  }
  node.append(el("h1", { text: report.feature || "Failed trial" }));
  note([report.status, report.convention, "seed " + report.plan.seed, plural(report.prior_trials, "earlier trial")].join(" · "));
  if (report.error) note(report.error);
  if (report.predates_definition) note("Some decisions predate the feature definition. Check for hindsight.");
  if (report.retrospective_holdout) note("Settings were frozen after the holdout began.");
  node.append(el("details", { class: "earlier" }, [el("summary", { text: "Settings and source versions" }),
    el("pre", { class: "scroll", text: JSON.stringify(report, null, 2) })]));
  if (!trials.date) {
    if (trials.days.length) node.append(trialTable(
      ["Return date", "Sample", "Used / eligible", "Return", "Added R²", "Overlap R²", "Failure"],
      trials.days.map(day => [mapButton(day.return_date, () => openFactors(report.id, day.return_date)),
        day.period, day.fit.used + " / " + day.fit.eligible, percent(day.fit.factor_return),
        percent(day.fit.incremental_r2), percent(day.fit.overlap_r2), day.fit.failure])));
    return node;
  }
  const day = trials.days.find(item => item.return_date === trials.date);
  node.append(mapButton("All dates", () => openFactors(report.id)),
    el("h2", { text: day.decision_date + " close → " + day.return_date + " close" }));
  const fit = day.fit, checks = day.validation;
  if (fit.failure) note("No estimate · " + fit.failure.replaceAll("_", " "));
  const stats = [["Used / eligible", fit.used + " / " + fit.eligible], ["Factor return", percent(fit.factor_return)],
    ["Added R²", percent(fit.incremental_r2)], ["Overlap R²", percent(fit.overlap_r2)]];
  node.append(el("div", { class: "stats" }, stats.map(([title, value]) =>
    el("div", { class: "count" }, [el("span", { text: title }), el("b", { text: value ?? "—" })]))));
  if (!checks.unrun) {
    const shuffle = checks.permutations;
    const missing = check => "Unrun · " + check.unrun.replaceAll("_", " ");
    const outcomes = [
      ["Within sectors", shuffle.unrun ? missing(shuffle) :
        (shuffle.tail_fraction == null ? "Failed draws" : percent(shuffle.tail_fraction) + " upper tail") +
        " · " + checks.trials + " shuffles"],
      ["Independent reread", checks.reread.unrun ? missing(checks.reread) : checks.reread.matched + " matched"]
    ];
    for (const [i, split] of checks.split.entries()) {
      outcomes.push(["Issuer split " + (i + 1), split.failure || (split.train + " train · " + split.test +
        " test · mean squared error " + split.baseline_error.toPrecision(3) + " → " + split.augmented_error.toPrecision(3))]);
    }
    node.append(trialTable(["Validation", "Result"], outcomes));
    const paired = checks.reread;
    if (paired.original_used != null) {
      note(paired.matched + " of " + paired.original_used + " original observations matched · " +
        paired.absent + " absent · " + paired.unknown + " without an exposure.");
    }
    if (paired.original && paired.reread) {
      node.append(trialTable(["Matched sample", "Factor return", "Added R²", "Failure"],
        [["Original", paired.original], ["Independent reread", paired.reread]].map(([label, fit]) =>
          [label, percent(fit.factor_return), percent(fit.incremental_r2), fit.failure])));
    }
  }
  node.append(el("details", { class: "earlier" }, [el("summary", { text: "Controls, missing inputs and validation" }),
    el("pre", { class: "scroll", text: JSON.stringify(day, null, 2) })]));
  const evidence = el("div", { class: "evidence" });
  const headers = ["Security", "Exposure", "Available UTC", "Weight", "Return", "Reading"];
  if (report.reread) headers.push("Reread", "Evidence");
  node.append(evidence, trialTable(headers,
    trials.rows.map(row => [row.security_id, row.exposure ? Number(row.exposure).toPrecision(5) : row.reason,
      row.available || null, row.weight || null,
      row.return ? percent(Number(row.return)) : null,
      row.reading_id ? mapButton(row.reading_date, async () => {
        await openRecord(evidence, row.member_id || row.reading_id, [], day.decision_date);
        evidence.scrollIntoView({ block: "nearest" });
      }) : null, ...(report.reread ? [row.reread_exposure || row.reread_reason || null,
        row.reread_id ? mapButton("Reread", async () => {
          await openRecord(evidence, row.reread_id, [], day.decision_date);
          evidence.scrollIntoView({ block: "nearest" });
        }) : null] : [])])));
  return node;
}

const risk = { summaries: [], selected: null, data: null };

function riskCovariance(f, a, b) {
  const i = f.securities.indexOf(a), j = f.securities.indexOf(b);
  const dot = (x, y) => x.reduce((sum, v, k) => sum + v * y[k], 0);
  const common = dot(f.exposures[i], f.factor_covariance.map(row => dot(row, f.exposures[j])));
  if (i === j) return common + f.specific_variance[i];
  for (const [rows, correlation] of f.peer_blocks || []) {
    const x = rows.indexOf(i), y = rows.indexOf(j);
    if (x >= 0 && y >= 0)
      return common + correlation[x][y] * Math.sqrt(f.specific_variance[i] * f.specific_variance[j]);
  }
  return common;
}

function renderRisk() {
  const node = el("div", { class: "features" });
  const note = text => node.append(el("p", { class: "muted", text }));
  const fmt = n => n == null ? "—" : n.toPrecision(4);
  const pct = n => (100 * n).toFixed(3) + "%";
  const report = risk.selected;
  if (report) node.append(mapButton("All comparisons", () => openRisk()));
  if (!report) {
    node.append(el("h1", { text: "Risk comparisons" }));
    note("Covariance forecasts and subsequent returns.");
    if (!risk.summaries.length) note("No saved comparisons. Use stated.risk.reports.save in Python.");
    else node.append(trialTable(["Comparison", "Saved UTC", "First close", "Last outcome", "Sessions"],
      risk.summaries.map(item => [mapButton(item.label, () => openRisk(item)),
        item.created.slice(0, 19).replace("T", " "), item.evaluation.first_close, item.evaluation.last_outcome,
        item.dates.length])));
    return node;
  }
  const { data, date, horizon } = risk;
  const f = data.candidate, names = f.securities;
  const a = names.includes(risk.security) ? risk.security : names[0];
  const others = names.filter(name => name !== a);
  const b = others.includes(risk.pair) ? risk.pair : others[0];
  node.append(el("h1", { text: report.label }));
  const controls = el("div", { class: "risk-controls" });
  node.append(controls);
  function select(label, options, value, change) {
    const input = el("select", { "aria-label": label }, options.map(text => el("option", { text, value: text })));
    input.value = value;
    input.onchange = () => change(input.value);
    controls.append(el("label", {}, [label, input]));
  }
  select("Close", report.dates, date, d => openRisk(report, d, horizon, a, b));
  select("Trading days", ["1", "21"], horizon, h => openRisk(report, date, h, a, b));
  if (a) select("Security", names, a, s => { risk.security = s; render(); });
  if (b) select("Compare with", others, b, s => { risk.pair = s; render(); });
  note(f.cutoff + " · " + names.length + " securities · " + f.diagnostics.missing_or_late + " late or missing returns");
  if (data.portfolio_risk) {
    const rows = [];
    const levels = Object.values(data.portfolio_risk.baseline).find(r => r?.loss_probabilities)?.loss_probabilities;
    const threshold = levels && risk.threshold in levels ? risk.threshold : "5";
    if (levels) select("Loss threshold (%)", Object.keys(levels), threshold, value => {
      risk.threshold = value;
      render();
    });
    let calibrated = false;
    let monthly = false;
    for (const [book, weights] of Object.entries(report.portfolios)) {
      for (const model of ["baseline", "candidate"]) {
        const r = data.portfolio_risk[model][book];
        const probability = r?.loss_probabilities?.[threshold] ?? r?.above_5pct;
        if (r?.calibrated) calibrated = true;
        if (r?.monthly_weight) monthly = true;
        const name = el("span", { text: book, title: Object.entries(weights).map(([s, w]) => s + " " + pct(w)).join(", ") });
        rows.push([name, model, ...(r ? [fmt(r.variance), pct(r.scale), pct(r.var_es["95"][0]),
          pct(r.var_es["99"][0]), pct(r.var_es["99"][1]), probability < .000005 ? "<0.001%" : pct(probability),
          r.fitted ? r.observations + (r.calibrated ? " / " + r.calibrated : "") : "Prior only"] : ["—", "—", "—", "—", "—", "—", "Unavailable"])]);
      }
    }
    node.append(el("h2", { text: "Portfolio losses · " + plural(Number(horizon), "trading day") }),
      trialTable(["Portfolio", "Model", "Variance", "Reference σ", "95% VaR", "99% VaR", "99% ES", "P(loss > " + threshold + "%)", "Fit / rank windows"], rows));
    note("Experimental · 99% VaR is the loss threshold for the worst 1% of outcomes. Expected shortfall (ES) averages those losses.");
    note("Fixed weights, additive returns. Variance is the original covariance forecast in squared returns. " +
      "Reference σ adjusts for recent shocks. Prior only uses a symmetric t with 6 degrees of freedom." +
      (horizon === "21" ? " The fit windows overlap." : ""));
    if (calibrated) {
      note("The second count shows past forecasts used to calibrate tail probabilities after market and portfolio moves.");
    }
    if (monthly) {
      note("The 21-day fit blends past portfolio losses with a volatility forecast that reacts more strongly to market declines. The adjustment depends on the portfolio’s signed market exposure.");
    }
  }
  if (a) {
    const variance = riskCovariance(f, a, a), vol = Math.sqrt(variance);
    const stats = [["Baseline volatility", pct(Math.sqrt(riskCovariance(data.baseline, a, a)))],
      ["Candidate volatility", pct(vol)]];
    if (b) {
      const cov = riskCovariance(f, a, b);
      stats.push(["Pair covariance", fmt(cov)], ["Pair correlation", fmt(cov / vol / Math.sqrt(riskCovariance(f, b, b)))]);
    }
    node.append(el("div", { class: "stats" }, stats.map(([title, value]) =>
      el("div", { class: "count" }, [el("span", { text: title }), el("b", { text: value })]))));
    const evidence = el("div", { class: "evidence" });
    const i = names.indexOf(a);
    const issuer = f.diagnostics.issuers?.[i];
    function reading(name, gap = "") {
      const id = f.diagnostics.readings?.[name]?.[a];
      if (!id) return gap;
      return mapButton("Reading", async () => {
        await openRecord(evidence, id, [], date);
        evidence.scrollIntoView({ block: "nearest" });
      });
    }
    const mix = f.diagnostics.business_mix?.[i], lines = f.settings?.business?.lines;
    if (mix && lines) {
      node.append(el("h2", { text: "Business mix used for " + a }));
      const rows = lines.map((name, j) => [name, mix[j]]).filter(([, share]) => share > 0);
      if (rows.length) {
        rows.sort((left, right) => right[1] - left[1]);
        node.append(trialTable(["Business line", "Model weight", "Latest disclosure"],
          rows.map(([name, share]) => [name, pct(share), reading(name, "—")])));
      } else note("No eligible business mix. The model uses the industry classification.");
    }
    node.append(el("h2", { text: a + " exposures" + (issuer ? " · Issuer " + issuer : "") }),
      trialTable(["Factor", "Group", "Loading", "Evidence or gap"], f.factors.map((name, k) =>
        [name, f.blocks[k], fmt(f.exposures[i][k]), reading(name, f.diagnostics.missing?.[name]?.[a])])), evidence);
    const move = data.moves?.attribution?.[a];
    if (move) {
      node.append(el("h2", { text: "Next close · " + pct(move.return) }));
      note(data.moves.outcome + " · Statistical attribution of the observed return. Variances are in squared fractional returns.");
      node.append(trialTable(["Group", "Contribution", "Prior variance"],
        Object.entries(move.contributions).map(([group, value]) => [group, pct(value), fmt(move.variances[group])])),
        el("details", { class: "earlier" }, [el("summary", { text: "Covariance cross terms" }),
          trialTable(["Pair", "Twice covariance"], Object.entries(move.cross_terms).map(([key, v]) => [key, fmt(v)]))]));
    } else note(horizon === "1" ? "No subsequent observation for this security." : "Select one day for realized attribution.");
  }
  const scores = report.scores[horizon];
  node.append(el("h2", { text: "Held-out comparison · " + plural(Number(horizon), "session") }));
  note(report.evaluation.first_close + " → " + report.evaluation.last_outcome +
       (report.retrospective ? " · Retrospective selection" : ""));
  if (scores.unrun) note(scores.unrun.replaceAll("_", " "));
  else {
    note("Negative QLIKE differences favor the candidate. Calibration target is 1.");
    node.append(trialTable(["Family", "Paired", "Excluded", "QLIKE difference", "Std. error", "Calibration · baseline → candidate"],
      Object.entries(scores).map(([name, score]) => {
        const diff = score.candidate_minus_baseline;
        return [name, diff.paired, score.candidate.excluded, fmt(diff.mean_diff), fmt(diff.se),
          fmt(score.baseline.calibration_pooled) + " → " + fmt(score.candidate.calibration_pooled)];
      })));
    if (scores.portfolios?.tails) {
      const checks = stress => trialTable(
        ["Portfolio", "Model", "Matched", "Prior", "Calibrated", "Breaches", "Rate", "Excess ratio", "E-value", "Quantile loss", "5% Brier"],
        scores.portfolios.tails.map(row => {
          const r = stress ? row.stress : row;
          return [row.book, row.model, r.paired, r.prior, r.calibrated, r.breaches,
            r.paired ? pct(r.breaches / r.paired) : "—", fmt(r.excess_ratio), fmt(r.underestimation_e), fmt(r.pinball), fmt(r.brier)];
        }));
      node.append(el("h2", { text: "Portfolio loss checks" }), checks(false));
      note("Target breach rate 1%. Lower quantile loss and Brier score are better. The Brier score checks the chance of losing more than 5%.");
      if (scores.portfolios.tails[0]?.stress) {
        note("The excess ratio compares total losses beyond 99% VaR with the amount implied by ES. Above 1 means the model underestimated the excess.");
        if ("underestimation_e" in scores.portfolios.tails[0]) {
          note("High e-values flag repeated or severe losses beyond VaR. A value of 20 is a 5% warning for a single preselected test. " +
            "Retrospective choices and scanning rows invalidate that guarantee. Low values cannot establish accuracy.");
        }
        node.append(el("h2", { text: "After market selloffs" }), checks(true));
        note("Same checks on closes when the past five market moves, scaled by their prior baseline volatility, sum to a loss above 1.5 × √5.");
      }
      if (scores.portfolios.tails[0]?.overlap) {
        const rows = scores.portfolios.tails.map(({ book, model, overlap }) => {
          const { groups, largest, offsets, min_rate, max_rate } = overlap;
          return [book, model, groups, largest ? largest.first + " → " + largest.last : "—",
            largest?.breaches, largest ? pct(largest.share) : "—",
            offsets ? pct(min_rate) + " – " + pct(max_rate) : "—"];
        });
        node.append(el("h2", { text: "Do breaches cluster in time?" }),
          trialTable(["Portfolio", "Model", "Clusters", "Largest by excess loss", "Breaches in cluster", "Share of excess", "Rate range"], rows));
        note("Across all closes, overlapping 21-day breaches form a cluster. Dates span the realized returns. Share of excess is the cluster’s fraction of all loss beyond VaR.");
        note("Rate range shows how often losses exceeded VaR when scoring every 21st close, varying the start date. It is not a confidence interval.");
      }
      note("Few independent extreme losses can make comparisons unreliable, especially with overlapping 21-day returns.");
    }
  }
  node.append(el("details", { class: "earlier" }, [el("summary", { text: "Settings, diagnostics and scores" }),
    el("pre", { class: "scroll", text: JSON.stringify({ report, settings: f.settings, diagnostics: f.diagnostics }, null, 2) })]));
  return node;
}

function render() {
  const forecasting = state.view === "risk";
  const asking = state.view === "ask" || state.view === "thread";
  const mapping = state.view === "map", factors = state.view === "factors";
  const nav = $("nav");
  const current = name => el("span", { text: name, "aria-current": "page" });
  const separator = () => el("span", { text: "/", "aria-hidden": "true" });
  nav.replaceChildren(state.view === "features" ? current("Features") : mapButton("Features", openFeatures));
  if (state.view === "feature" || state.view === "review") {
    nav.append(separator(), current(featureName(state[state.view].definition)));
  } else if (state.view === "series") {
    const { definition, subject } = state.series;
    const back = () => history.state?.route?.fromTable ? history.back() : openFeature(definition.id);
    nav.append(separator(), mapButton(featureName(definition), back), separator(), current(subject));
  }
  if (!state.status?.review) {
    const other = el("details", {}, [el("summary", { text: "Other views" })]);
    for (const [name, open, here] of [["Ask", openAsk, asking], ["Map", openMap, mapping],
        ["Factors", () => openFactors(), factors], ["Risk", () => openRisk(), forecasting]]) {
      if (here) nav.append(separator(), current(name));
      else other.append(mapButton(name, open));
    }
    nav.append(other);
  }
  $("main").classList.toggle("reviewing", state.view === "review");
  $("view").replaceChildren(state.view === "review" ? renderReview(state.review) : forecasting ? renderRisk() : factors ? renderFactors() : mapping ? renderMap() : state.view === "feature" ? renderFeature(state.feature)
    : state.view === "series" ? renderSeries(state.series) : state.view === "ask" ? renderAsk(state.threads)
    : state.view === "thread" ? renderThread(state.thread) : renderFeatures(state.coverage));
  renderStatus();
}

// The foot of the page: the workspace folder and the layers attached to it.
function renderStatus() {
  const status = state.status;
  if (!status) return $("status").textContent = "";
  const home = status.workspace.replace(/^\/Users\/[^/]+|^\/home\/[^/]+/, "~");
  const base = (status.layers || []).filter((layer) => !layer.writable).map((layer) => `${layer.name} ${layer.version}`);
  $("status").textContent = [home, ...(base.length ? base : ["no base layer attached"])].join(" · ");
}

(async () => {
  try { state.status = await api("/api/status"); } catch (error) { state.status = null; }
  if (history.state?.route) await navigate(history.state.route, history.state);
  else if (state.status?.review) await openReview(state.status.review);
  else await openFeatures();
})();
