// The home page's map: an invented economy of several hundred companies whose links appear, change and
// end as the date moves. Every company, link and figure here is made up for the illustration.
(function () {
  var root = document.getElementById("econ"); if (!root) return;
  var canvas = root.querySelector("canvas"), ctx = canvas.getContext("2d");
  var DAY = 864e5, T0 = Date.UTC(2016, 0, 1);
  function day(s) { return Math.round((Date.parse(s + "T00:00:00Z") - T0) / DAY); }
  var TEND = day("2026-12-01"), TSTOP = day("2024-08-06"), MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
  function fmt(t) { var d = new Date(T0 + Math.floor(t) * DAY); return MONTHS[d.getUTCMonth()] + " " + d.getUTCDate() + ", " + d.getUTCFullYear(); }
  var seed = 11;
  function rnd() { seed = seed + 0x6D2B79F5 | 0; var x = Math.imul(seed ^ seed >>> 15, 1 | seed); x = x + Math.imul(x ^ x >>> 7, 61 | x) ^ x; return ((x ^ x >>> 14) >>> 0) / 4294967296; }
  function pick(list) { return list[Math.floor(rnd() * list.length)]; }

  // ---------- The invented economy ----------
  // name, x, y, companies, hue, name endings, share that come to describe power as a constraint, related sectors
  var SECTORS = [
    ["Technology", 330, 270, 64, 255, ["Systems", "Software", "Data", "Cloud", "Labs"], 0.5, [1, 2, 10]],
    ["Semiconductors", 650, 150, 36, 278, ["Semiconductor", "Devices", "Micro", "Photonics"], 0.45, [0, 6]],
    ["Communications", 170, 560, 32, 305, ["Media", "Networks", "Wireless", "Broadcasting"], 0.1, [0, 3]],
    ["Consumer", 460, 660, 58, 335, ["Brands", "Foods", "Retail", "Home", "Apparel"], 0.03, [2, 6, 7]],
    ["Health care", 800, 750, 56, 168, ["Therapeutics", "Medical", "Bio", "Health", "Diagnostics"], 0.02, [3, 7]],
    ["Financials", 800, 450, 60, 222, ["Capital", "Partners", "Bancorp", "Financial", "Insurance"], 0.02, [0, 3, 6, 10]],
    ["Industrials", 1110, 280, 66, 200, ["Industrial", "Controls", "Flow", "Machinery", "Logistics"], 0.22, [7, 8, 1, 9]],
    ["Materials", 1410, 190, 34, 42, ["Castings", "Alloys", "Chemicals", "Materials", "Packaging"], 0.12, [6, 8]],
    ["Energy", 1440, 510, 44, 24, ["Energy", "Petroleum", "Midstream", "Resources"], 0.25, [6, 9, 7]],
    ["Utilities", 1190, 710, 32, 150, ["Utilities", "Power", "Electric", "Water"], 0.6, [8, 6, 10]],
    ["Real estate", 940, 110, 30, 62, ["Properties", "Realty", "Data Centers", "Storage"], 0.35, [0, 9, 5]]
  ];
  var A = "Ar Bex Cor Dav El Fen Gal Hask Ivo Jun Kel Lor Mar Nor Or Pel Quin Ros Sel Tor Ul Ver Wen Yar Zel Bren Cald Dor Est Fal".split(" ");
  var B = "den vik mont lix ston wick mar rin dale nex tis von bry lund mere gate fore lan ric sa".split(" ");
  var nodes = [], bySector = [], taken = {};
  SECTORS.forEach(function (S, s) {
    var R = 17 * Math.sqrt(S[3]), sizes = [], list = [];
    for (var i = 0; i < S[3]; i++) sizes.push(Math.pow(rnd(), 3));
    sizes.sort(function (a, b) { return b - a; });
    sizes.forEach(function (size, i) {
      var r = 2.2 + 6.5 * Math.sqrt(size), x, y;
      for (var tries = 0; tries < 80; tries++) {
        var ang = rnd() * 6.2832, d = R * Math.sqrt(rnd()) * (0.3 + 0.7 * i / S[3]);
        x = S[1] + Math.cos(ang) * d; y = S[2] + Math.sin(ang) * d;
        if (list.every(function (m) { return Math.hypot(m.x - x, m.y - y) > m.r + r + 3.5; })) break;
      }
      var name; do { name = pick(A) + pick(B) + " " + pick(S[5]); } while (taken[name]);
      taken[name] = true;
      var n = { id: nodes.length, s: s, x: x, y: y, r: r, name: name, from: rnd() < 0.82 ? -1 : 200 + rnd() * TEND * 0.85, to: Infinity, into: -1,
        power: rnd() < S[6] ? TEND * (rnd() < 0.12 ? rnd() * 0.5 : 0.5 + 0.5 * Math.pow(rnd(), 0.7)) : Infinity, links: [] };
      nodes.push(n); list.push(n);
    });
    bySector.push(list);
  });
  // The company on the card above, and the companies around it, are placed by hand.
  function named(s, i, name) { var n = bySector[s][i]; n.name = name; n.from = -1; n.fixed = true; return n; }
  var ostv = named(6, 5, "Ostrava Industrial"), halden = named(8, 1, "Halden Energy"), brenner = named(7, 6, "Brenner Castings"), tessel = named(7, 12, "Tessel Alloys"),
    kestrel = named(5, 4, "Kestrel Partners"), varga = named(6, 34, "Varga Controls"), pelham = named(6, 9, "Pelham Flow"), meridian = named(6, 14, "Meridian Fluid"), norvik = named(9, 5, "Norvik Utilities");
  nodes.forEach(function (n) { n.tick = n.name.replace(/[^A-Za-z]/g, "").slice(0, 4).toUpperCase(); });
  ostv.tick = "OSTV";

  var edges = [], pairs = {};
  function link(a, b, kind, from, to, label, say, form) {
    var e = { a: a, b: b, kind: kind, from: from, to: to, label: label, say: say, src: form + " · " + fmt(from), bend: (rnd() - 0.5) * 0.36 };
    edges.push(e); return e;
  }
  nodes.forEach(function (a) {
    if (a === ostv || a === varga) return;
    var k = 1 + (rnd() < 0.55) + (rnd() < 0.25) + (a.r > 6 ? 1 : 0);
    for (var i = 0; i < k; i++) {
      var q = rnd(), b = q < 0.12 ? pick(bySector[5]) : pick(bySector[q < 0.7 ? a.s : pick(SECTORS[a.s][7])]);
      var key = Math.min(a.id, b.id) + "-" + Math.max(a.id, b.id);
      if (b === a || b === ostv || b === varga || pairs[key]) continue;
      pairs[key] = true;
      var base = Math.max(a.from, b.from, 0) + 20, from = rnd() < 0.4 ? base + rnd() * 420 : base + rnd() * (TEND - base), to = rnd() < 0.24 ? from + 300 + rnd() * 2200 : Infinity, p;
      if (from >= TEND) continue;
      if (q < 0.12) { p = (5 + rnd() * 9).toFixed(1); link(b, a, "hold", from, to, "holds " + p + "%", b.name + " holds " + p + "% of " + a.name + ".", "SC 13G"); }
      else if (rnd() < 0.6) { p = Math.round(10 + rnd() * 20); link(a, b, "cust", from, to, "customer, " + p + "%", b.name + " is " + p + "% of " + a.name + "'s revenue.", "10-K"); }
      else if (rnd() < 0.3) link(b, a, "sole", from, to, "sole supplier", b.name + " is " + a.name + "'s only source of a key input.", "10-K");
      else link(b, a, "supp", from, to, "supplier", b.name + " supplies " + a.name + ".", "10-K");
    }
  });
  // Acquisitions: a link while the deal is pending, then the target joins its acquirer.
  for (var d = 0; d < 30; d++) {
    var target = pick(nodes), buyer = pick(bySector[target.s]), said = 300 + rnd() * (TEND - 700), closed = said + 120 + rnd() * 240;
    if (target.fixed || target.to < Infinity || target.r > 4.8 || buyer.r < 5 || buyer === target || buyer.to < Infinity || target.from > said - 200 || buyer.from > said) continue;
    target.to = closed; target.into = buyer.id;
    link(buyer, target, "deal", said, closed, "acquiring", buyer.name + " is acquiring " + target.name + ", pending.", "8-K");
  }
  function hand(a, b, kind, from, to, label, say, form, note) { var e = link(a, b, kind, day(from), to ? day(to) : Infinity, label, say, form); if (note) e.src += " · " + note; }
  hand(brenner, ostv, "sole", "2022-02-24", null, "sole supplier", "Brenner Castings is Ostrava's only source of pump housings.", "10-K", "risk factors");
  hand(ostv, norvik, "cust", "2022-02-24", "2023-02-23", "customer, 11%", "Norvik Utilities is 11% of Ostrava's revenue.", "10-K");
  hand(tessel, ostv, "supp", "2022-02-24", "2023-09-12", "supply agreement", "Tessel Alloys supplies Ostrava under a long-term agreement.", "10-K");
  hand(pelham, halden, "cust", "2022-03-01", null, "customer, 17%", "Halden Energy is 17% of Pelham Flow's revenue.", "10-K");
  hand(brenner, meridian, "supp", "2022-11-03", null, "supplier", "Brenner Castings supplies Meridian Fluid.", "10-Q");
  hand(ostv, halden, "cust", "2023-02-23", "2024-02-22", "customer, 12%", "Halden Energy is 12% of Ostrava's revenue.", "10-K", "“one customer accounted for 12%”");
  hand(ostv, halden, "cust", "2024-02-22", null, "customer, 14%", "Halden Energy is 14% of Ostrava's revenue.", "10-K", "“one customer accounted for 14%”");
  hand(varga, halden, "cust", "2023-03-10", null, "customer", "Varga Controls names Halden Energy as a major customer.", "10-K");
  hand(kestrel, ostv, "hold", "2024-06-03", null, "holds 9.8%", "Kestrel Partners holds 9.8% of Ostrava.", "SC 13D");
  hand(ostv, varga, "deal", "2024-07-15", "2024-11-20", "acquiring, $410M", "Ostrava is acquiring Varga Controls for $410M in cash, pending.", "8-K", "merger agreement");
  varga.to = day("2024-11-20"); varga.into = ostv.id;
  // A link cannot outlast either of its companies.
  edges = edges.filter(function (e) { e.to = Math.min(e.to, e.a.to, e.b.to); if (e.from >= e.to) return false; e.a.links.push(e); e.b.links.push(e); return true; });

  // ---------- State ----------
  var t = TSTOP, playing = false, speed = 0, stopAt = TEND, focus = null, hover = null, feat = "", W = 0, H = 0, scale = 1, panelW = 0;
  var cam = { x: 800, y: 450, z: 1 }, goal = { x: 800, y: 450, z: 1 }, shown = -1, shownFocus = null, shownFeat = null, visible = false, last = 0;
  var $ = function (id) { return document.getElementById(id); };
  var range = $("econ-range"), playBtn = $("econ-play"), panel = $("econ-panel"), chips = [].slice.call(root.querySelectorAll("[data-feat]"));
  range.max = TEND; range.value = t;
  function live(e) { return e.from <= t && t < e.to; }
  function alive(n) { return n.from <= t && t < n.to; }
  function at(n) {   // where a company is drawn: a target moves into its acquirer over its last weeks
    if (n.into < 0 || t < n.to - 45) return n;
    var u = Math.min(1, (t - (n.to - 45)) / 45), m = nodes[n.into]; u = u * u;
    return { x: n.x + (m.x - n.x) * u, y: n.y + (m.y - n.y) * u };
  }
  function sx(x) { return (W - panelW) / 2 + (x - cam.x) * scale * cam.z; }
  function sy(y) { return H / 2 + (y - cam.y) * scale * cam.z; }
  function has(n) {   // whether the lit feature is true of a company on this date
    if (feat === "power") return n.power <= t;
    return n.links.some(function (e) { return live(e) && (feat === "sole" ? e.kind === "sole" && e.b === n : e.kind === "cust" && e.a === n); });
  }
  function resize() {
    var box = canvas.getBoundingClientRect(), dpr = Math.min(2, window.devicePixelRatio || 1);
    W = box.width; H = box.height; canvas.width = W * dpr; canvas.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    scale = Math.min(W / 1640, H / 930);
  }
  function setFocus(n) {
    focus = n; panelW = n && W > 860 ? 350 : 0;
    if (!n) { goal = { x: 800, y: 450, z: 1 }; return; }
    var x0 = n.x, x1 = n.x, y0 = n.y, y1 = n.y;
    n.links.forEach(function (e) { if (!live(e)) return; var m = e.a === n ? e.b : e.a; x0 = Math.min(x0, m.x); x1 = Math.max(x1, m.x); y0 = Math.min(y0, m.y); y1 = Math.max(y1, m.y); });
    goal = { x: (x0 + x1) / 2, y: (y0 + y1) / 2, z: Math.max(1.5, Math.min(4.2, (W - panelW) * 0.62 / ((x1 - x0 + 60) * scale), H * 0.62 / ((y1 - y0 + 60) * scale))) };
  }

  // ---------- Drawing ----------
  function curve(e, upTo) {
    var a = at(e.a), b = at(e.b), ax = sx(a.x), ay = sy(a.y), bx = sx(b.x), by = sy(b.y), cx = (ax + bx) / 2 - (by - ay) * e.bend, cy = (ay + by) / 2 + (bx - ax) * e.bend;
    if (upTo < 1) { var qx = ax + (cx - ax) * upTo, qy = ay + (cy - ay) * upTo, rx = cx + (bx - cx) * upTo, ry = cy + (by - cy) * upTo; bx = qx + (rx - qx) * upTo; by = qy + (ry - qy) * upTo; cx = qx; cy = qy; }
    ctx.moveTo(ax, ay); ctx.quadraticCurveTo(cx, cy, bx, by);
    return [(ax + 2 * cx + bx) / 4, (ay + 2 * cy + by) / 4];
  }
  function text(str, x, y, font, color, align) {
    ctx.font = font; ctx.textAlign = align || "center"; ctx.lineWidth = 4; ctx.strokeStyle = "rgba(11,11,16,0.85)"; ctx.lineJoin = "round";
    ctx.strokeText(str, x, y); ctx.fillStyle = color; ctx.fillText(str, x, y);
  }
  function render() {
    ctx.clearRect(0, 0, W, H);
    var z = cam.z, near = {}, labels = [], count = 0, lit = 0, linked = 0;
    if (focus) { near[focus.id] = true; focus.links.forEach(function (e) { if (live(e)) near[e.a.id] = near[e.b.id] = true; }); }
    // Links that are neither new nor ending go down in one stroke.
    ctx.beginPath();
    edges.forEach(function (e) {
      if (!live(e)) return; linked++;
      if (t - e.from < 150 || (focus && (e.a === focus || e.b === focus))) return;
      curve(e, 1);
    });
    ctx.lineWidth = 0.7; ctx.strokeStyle = "rgba(205,205,235," + (focus || feat ? 0.05 : Math.min(0.2, 0.085 + 0.03 * z)) + ")"; ctx.stroke();
    edges.forEach(function (e) {
      var mine = focus && (e.a === focus || e.b === focus), age = t - e.from, gone = t - e.to;
      if (gone >= 0 && gone < 60 && e.kind !== "deal" && !(e.a.to <= t) && !(e.b.to <= t)) {   // just ended
        ctx.beginPath(); curve(e, 1); ctx.lineWidth = 1; ctx.strokeStyle = "rgba(242,180,126," + 0.7 * (1 - gone / 60) * (focus && !mine ? 0.3 : 1) + ")"; ctx.stroke(); return;
      }
      if (!live(e) || (age >= 150 && !mine)) return;
      var fresh = Math.max(0, 1 - age / 150), mid;
      ctx.beginPath(); mid = curve(e, Math.min(1, age / 22));
      ctx.lineWidth = mine ? 1.6 : 0.8 + fresh * 0.9;
      ctx.strokeStyle = e.kind === "deal" ? "rgba(242,180,126," + (mine ? 0.95 : 0.75) + ")" : "rgba(169,139,255," + (mine ? 0.95 : (0.12 + 0.75 * fresh) * (focus || feat ? 0.35 : 1)) + ")";
      ctx.stroke();
      if (mine && age > 22) labels.push([e.label, mid[0], mid[1], age < 150]);
    });
    nodes.forEach(function (n) {
      n.on = alive(n); if (!n.on) return; count++;
      var p = at(n), born = n.from > 0 ? Math.min(1, (t - n.from) / 30) : 1, leaving = n.into >= 0 && t > n.to - 45 ? 1 - (t - (n.to - 45)) / 45 : 1;
      var x = sx(p.x), y = sy(p.y), r = Math.max(1.1, n.r * scale * Math.pow(z, 0.8) * born * (0.35 + 0.65 * leaving)), on = feat ? has(n) : true, dim = (focus && !near[n.id]) || (feat && !on);
      n.sx = x; n.sy = y; n.sr = r;
      if (x < -40 || x > W + 40 || y < -40 || y > H + 40) return;
      if (feat && on) { lit++; ctx.beginPath(); ctx.arc(x, y, r + 7, 0, 6.2832); ctx.fillStyle = "rgba(169,139,255,0.16)"; ctx.fill(); }
      if (born < 1) { ctx.beginPath(); ctx.arc(x, y, r + 14 * born, 0, 6.2832); ctx.strokeStyle = "rgba(169,139,255," + (1 - born) + ")"; ctx.lineWidth = 1; ctx.stroke(); }
      ctx.beginPath(); ctx.arc(x, y, r, 0, 6.2832);
      ctx.fillStyle = n === focus || (feat && on) ? "#A98BFF" : leaving < 1 ? "#F2B47E" : "hsla(" + SECTORS[n.s][4] + ",38%,76%," + (dim ? 0.16 : 0.92) + ")"; ctx.fill();
      if (n === hover || n === focus) { ctx.beginPath(); ctx.arc(x, y, r + 4, 0, 6.2832); ctx.strokeStyle = "rgba(255,255,255,0.8)"; ctx.lineWidth = 1; ctx.stroke(); }
      if (near[n.id] || n === hover || (z > 2 && !focus && r > 9)) text(n.name, x, y + r + 15, (n === focus ? "600 " : "500 ") + "12.5px Geist, system-ui, sans-serif", "rgba(255,255,255," + (n === focus || n === hover ? 1 : 0.82) + ")");
    });
    var fade = Math.max(0, Math.min(1, 2.1 - z));
    if (fade > 0) SECTORS.forEach(function (S) {
      text(S[0].toUpperCase().split("").join(" "), sx(S[1]), sy(S[2] - 17 * Math.sqrt(S[3]) - 16), "500 10.5px 'Geist Mono', ui-monospace, monospace", "rgba(255,255,255," + 0.5 * fade * (focus ? 0.5 : 1) + ")");
    });
    labels.forEach(function (l) { text(l[0], l[1], l[2] + 4, "11px 'Geist Mono', ui-monospace, monospace", l[3] ? "#CDBBFF" : "rgba(255,255,255,0.72)"); });
    return [count, linked, lit];
  }

  // ---------- The date, the counts and the company panel ----------
  function row(parent, cls, str) { var el = document.createElement("div"); el.className = cls; el.textContent = str; parent.appendChild(el); return el; }
  function write(counts) {
    var d = Math.floor(t);
    if (d === shown && focus === shownFocus && feat === shownFeat) return;
    shown = d; shownFocus = focus; shownFeat = feat;
    var date = new Date(T0 + d * DAY);
    $("econ-year").textContent = date.getUTCFullYear(); $("econ-day").textContent = MONTHS[date.getUTCMonth()] + " " + date.getUTCDate();
    $("econ-count").textContent = feat ? counts[2] + " of " + counts[0] + " companies" : counts[0] + " companies · " + counts[1].toLocaleString("en-US") + " links";
    panel.hidden = !focus; if (!focus) return;
    var list = $("econ-links"); list.textContent = "";
    $("econ-name").textContent = focus.name; $("econ-meta").textContent = focus.tick + " · " + SECTORS[focus.s][0]; $("econ-asof").textContent = "As of " + date.toISOString().slice(0, 10);
    if (!alive(focus)) { row(list, "none", t < focus.from ? "Not yet public on this date." : "Acquired by " + nodes[focus.into].name + "."); return; }
    var mine = focus.links.filter(live).sort(function (a, b) { return b.from - a.from; });
    mine.slice(0, 7).forEach(function (e) { var li = row(list, "fact" + (t - e.from < 150 ? " new" : ""), ""); row(li, "say", e.say); row(li, "src", e.src); });
    if (!mine.length) row(list, "none", "Nothing recorded yet on this date.");
    if (mine.length > 7) row(list, "none", "and " + (mine.length - 7) + " more");
  }
  function frame(now) {
    var dt = Math.min(0.05, (now - last) / 1000); last = now;
    if (playing) { t += speed * dt; if (t >= stopAt) { t = stopAt; stop(); if (stopAt === TSTOP && !focus) setFocus(ostv); stopAt = TEND; } range.value = t; }
    var k = 1 - Math.exp(-dt * 3.2); cam.x += (goal.x - cam.x) * k; cam.y += (goal.y - cam.y) * k; cam.z += (goal.z - cam.z) * k;
    write(render());
    if (visible) requestAnimationFrame(frame);
  }
  function stop() { playing = false; playBtn.textContent = "Play"; }
  function play(from, until, seconds) { if (from !== null) t = from; stopAt = until; speed = (until - t) / seconds; playing = true; playBtn.textContent = "Pause"; }
  playBtn.addEventListener("click", function () { if (playing) return stop(); if (t >= TEND - 1) t = 0; play(null, TEND, Math.max(3, (TEND - t) / 230)); });
  range.addEventListener("input", function () { stop(); stopAt = TEND; t = +range.value; });
  chips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      feat = feat === chip.dataset.feat ? "" : chip.dataset.feat;
      chips.forEach(function (c) { c.setAttribute("aria-pressed", c.dataset.feat === feat ? "true" : "false"); });
      if (feat && focus) setFocus(null);
    });
  });
  $("econ-back").addEventListener("click", function () { setFocus(null); });
  function under(ev) {
    var box = canvas.getBoundingClientRect(), x = ev.clientX - box.left, y = ev.clientY - box.top, best = null, bd = 1e9;
    nodes.forEach(function (n) { if (!n.on) return; var dd = Math.hypot(n.sx - x, n.sy - y) - n.sr; if (dd < 9 && dd < bd) { bd = dd; best = n; } });
    return best;
  }
  canvas.addEventListener("mousemove", function (ev) { hover = under(ev); canvas.style.cursor = hover ? "pointer" : "default"; });
  canvas.addEventListener("mouseleave", function () { hover = null; });
  canvas.addEventListener("click", function (ev) { var n = under(ev); if (n && feat) { feat = ""; chips.forEach(function (c) { c.setAttribute("aria-pressed", "false"); }); } setFocus(n); });
  new ResizeObserver(function () { resize(); if (focus) setFocus(focus); }).observe(canvas);
  resize();
  // It draws only while on screen, and the first time it is seen it builds from 2016 and settles on one company.
  var first = true, still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  new IntersectionObserver(function (entries) {
    var was = visible; visible = entries[0].isIntersecting;
    if (visible && first && entries[0].intersectionRatio > 0.45) { first = false; if (still) setFocus(ostv); else play(0, TSTOP, 13); }
    if (visible && !was) { last = performance.now(); requestAnimationFrame(frame); }
  }, { threshold: [0, 0.5] }).observe(canvas);
})();
