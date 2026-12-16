/* The risk map: which companies the risk model's forecast ties together on a date, and what names each tie.
   It fills every <div class="rm" data-src="risk-map/">. Nothing here is invented or estimated in the page: it
   draws the files of a map, and beside each date's map the optional risk-DATE.json that risk_ledger.py writes,
   which says how each company's forecast variance divides, and the optional days.json and days/N.json, which
   hold each company day by day. data-rows sets how many rows the lists show. data-lists="off" leaves the lists
   of links out: the map takes the full width, and a selected company's panel sits under it beside its days. */
(function () {
  "use strict";
  var PARTS = ["industry", "style", "mix", "deal", "unnamed"];
  var LABEL = { industry: "Same industry", style: "Shared traits", mix: "Overlapping sales", deal: "Pending deal", unnamed: "Other" };
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); };
  var pretty = function (s) { s = String(s).replace(/_/g, " "); return s.charAt(0).toUpperCase() + s.slice(1); };
  var day = function (d) { return MONTHS[+d.slice(5, 7) - 1] + " " + +d.slice(8, 10) + ", " + d.slice(0, 4); };

  // How a stock's forecast variance divides, as one bar with every part's number in a key under it. `five` are
  // whole percentages in the order of RISK. The last is what is left to the company and the companies it is
  // linked to. `results`, when given, is the jump expected on a scheduled release, drawn as a part of its own.
  // A part below zero is hatched and sits to the left of the line that marks zero.
  var RISK = [["market", "Market"], ["industry", "Industry"], ["style", "Style"], ["unnamed", "Statistical"], ["own", "Peers and own"]];
  var pct = function (v) { return (v < 0 ? "−" : "") + Math.abs(v) + "%"; };
  function riskBar(five, results) {
    var parts = RISK.map(function (p, n) { return { color: p[0], name: p[1], v: five[n], cls: five[n] < 0 ? "neg" : "" }; });
    if (results) parts.push({ color: "own", name: "Results", v: results, cls: "results" });
    var paint = function (p) { return 'class="' + p.cls + '" style="background-color:var(--rm-' + p.color + ')'; };
    var seg = function (p) { return "<i " + paint(p) + ";flex:" + Math.abs(p.v) + ' 1 0" title="' + p.name + " " + pct(p.v) + '"></i>'; };
    var below = parts.filter(function (p) { return p.v < 0; }), above = parts.filter(function (p) { return p.v > 0; });
    var said = parts.map(function (p) { return p.name + " " + pct(p.v); }).join(", ");
    return '<div class="rk"><div class="rk-bar" role="img" aria-label="' + said + '">' + below.map(seg).join("") + (below.length ? '<i class="zero"></i>' : "") + above.map(seg).join("") +
      '</div><div class="rk-key">' + parts.map(function (p) { return "<span><i " + paint(p) + '"></i>' + p.name + " <b>" + pct(p.v) + "</b></span>"; }).join("") + "</div></div>";
  }
  window.RiskParts = { bar: riskBar };

  Array.prototype.forEach.call(document.querySelectorAll(".rm"), function (root) {
    if (!root.hasAttribute("data-lazy") || !window.IntersectionObserver) return start(root);
    var observer = new IntersectionObserver(function (entries) {
      if (!entries.some(function (entry) { return entry.isIntersecting; })) return;
      observer.disconnect();
      start(root);
    }, { rootMargin: "600px 0px" });
    observer.observe(root);
  });

  function start(root) {
    var src = root.getAttribute("data-src") || "risk-map/", rows = +root.getAttribute("data-rows") || 10, lists = root.getAttribute("data-lists") !== "off";
    root.innerHTML =
      '<div class="rm-stage"><canvas role="img" aria-label="A map of about a thousand companies. Each sits near the companies its stock is forecast to move with, and lines join the most strongly tied, colored by what accounts for the tie."></canvas>' +
      '<div class="rm-hud"><b></b><span></span><div></div></div><div class="rm-tip" hidden></div></div>' +
      '<aside class="rm-panel" aria-live="polite"></aside>' +
      '<section class="rm-company" aria-live="polite" hidden></section>' +
      '<div class="rm-bar"><button type="button" class="rm-play">Play</button>' +
      '<div class="rm-track"><input type="range" min="0" max="0" step="1" value="0" aria-label="Date"><div class="rm-years" aria-hidden="true"></div></div>' +
      '<div class="rm-legend">' + PARTS.map(function (k) { return '<button type="button" aria-pressed="true" data-part="' + k + '"><i style="background:var(--rm-' + k + ')"></i>' + LABEL[k] + "</button>"; }).join("") + "</div>" +
      '<input class="rm-find" type="search" placeholder="Find a company or ticker" aria-label="Find a company or ticker"></div>';
    var $ = function (q) { return root.querySelector(q); };
    var cv = $("canvas"), ctx = cv.getContext("2d"), panel = $(".rm-panel"), range = $(".rm-track input"), tip = $(".rm-tip");
    if (!lists) { root.classList.add("rm-wide"); panel.hidden = true; }
    var S = { index: null, maps: {}, map: null, from: null, t: 1, sel: null, pair: null, hover: null, hidden: {}, view: { k: 1, x: 0, y: 0 }, playing: false, mix: {}, hist: {} };
    var getJSON = function (name) { return fetch(src + name).then(function (r) { if (!r.ok) throw new Error(name); return r.json(); }); };

    function loadMap(date) {
      if (S.maps[date]) return Promise.resolve(S.maps[date]);
      // A map without the file of shares is still a map: its panel then shows the one figure the map itself carries.
      return Promise.all([getJSON(date + ".json"), getJSON("risk-" + date + ".json").catch(function () { return null; })]).then(function (got) {
        var m = got[0], risk = got[1];
        m.day = risk && risk.day;
        m.nodes = m.nodes.map(function (a, n) { return { c: a[0], x: a[1] / 1000, y: a[2] / 1000, cap: a[3], vol: a[4] / 1000, own: a[5] / 100, share: risk && risk.shares[n] }; });
        m.at = {}; m.nodes.forEach(function (n, i) { m.at[n.c] = i; });
        m.adj = m.nodes.map(function () { return []; }); m.key = {};
        m.links = m.links.map(function (a) {
          var l = { i: a[0], j: a[1], parts: a.slice(2, 7).map(function (v) { return v / 100; }), overlap: a[7] / 100, common: a[8], rank: 99 };
          l.strength = l.parts.reduce(function (s, v) { return s + v; }, 0);
          var b = 0; for (var p = 1; p < 5; p++) if (l.parts[p] > l.parts[b]) b = p; l.kind = PARTS[b];
          var ca = m.nodes[l.i].c, cb = m.nodes[l.j].c; l.key = ca < cb ? ca + "-" + cb : cb + "-" + ca; m.key[l.key] = l;
          m.adj[l.i].push(l); m.adj[l.j].push(l); return l;
        });
        m.adj.forEach(function (a) { a.sort(function (p, q) { return q.strength - p.strength; }).forEach(function (l, r) { l.rank = Math.min(l.rank, r); }); });
        var caps = m.nodes.map(function (n) { return n.cap; }).sort(function (a, b) { return b - a; });
        m.big = caps[Math.min(60, caps.length - 1)];
        var by = {}; m.nodes.forEach(function (n) { var k = S.index.companies[n.c][3]; (by[k] = by[k] || []).push(n); });
        var mid = function (a) { a = a.slice().sort(function (p, q) { return p - q; }); return a[a.length >> 1]; };
        m.labels = Object.keys(by).filter(function (k) { return by[k].length >= 12; }).map(function (k) {
          return { name: pretty(k), x: mid(by[k].map(function (n) { return n.x; })), y: mid(by[k].map(function (n) { return n.y; })) }; });
        m.label = {}; m.labels.forEach(function (b) { m.label[b.name] = b; });
        m.top = m.links.slice().sort(function (a, b) { return b.strength - a.strength; });
        return (S.maps[date] = m);
      });
    }

    function show(i, animate) {
      var date = S.index.dates[i];
      return loadMap(date).then(function (m) {
        // A change of date is one continuous move: a company in both maps slides to its new place, and a link in
        // both stays drawn the whole way. Only what is new fades in, and only what is gone fades out.
        var ms = animate && S.map && S.map !== m ? (S.playing ? 1100 : 450) : 0;
        S.from = ms ? S.map : null; S.linear = S.playing; S.map = m; S.t = ms ? 0 : 1; S.i = i; range.value = i;
        $(".rm-hud b").textContent = date.slice(0, 4); $(".rm-hud span").textContent = day(date).replace(/, \d+$/, "");
        $(".rm-hud div").textContent = m.nodes.length.toLocaleString() + " companies";
        render();
        if (!ms) { draw(); return; }
        return new Promise(function (done) {
          var t0 = performance.now();
          (function step(now) {
            if (S.map !== m) return done();
            S.t = Math.min(1, (now - t0) / ms); draw();
            S.t < 1 ? requestAnimationFrame(step) : done();
          })(t0);
        });
      });
    }

    /* ---- the map ---- */
    function size() { var r = cv.getBoundingClientRect(), d = window.devicePixelRatio || 1; cv.width = r.width * d; cv.height = r.height * d; draw(); }
    var moving = function () { return S.from && S.t < 1; };
    // About a third of the drawn links change from one date to the next, so redrawing them at every step of a
    // run is a flicker. While the dates play, only the companies move, with the links of a selected company;
    // the rest of the links come back when the run stops.
    var Q = { from: 0, to: 0, t0: 0 };
    var quiet = function () { var t = Math.min(1, (performance.now() - Q.t0) / 500); return Q.from + (Q.to - Q.from) * t; };
    function hush(to) {
      Q.from = quiet(); Q.to = to; Q.t0 = performance.now();
      (function step() { draw(); if (performance.now() - Q.t0 < 520) requestAnimationFrame(step); })();
    }
    var eased = function () { return S.linear ? S.t : S.t * S.t * (3 - 2 * S.t); };
    function screen(x, y, r) {
      var s = Math.min(r.width / 2.25, r.height / 2.15) * S.view.k;
      return [r.width / 2 + S.view.x + x * s, r.height / 2 + 14 + S.view.y - y * s];
    }
    // Where a company is right now: on its way from its place in the last map to its place in this one.
    function where(c, r) {
      var m = S.map, i = m.at[c], o = moving() ? S.from.at[c] : null, a = i == null ? null : m.nodes[i], b = o == null ? null : S.from.nodes[o];
      if (a && b) { var e = eased(); return screen(b.x + (a.x - b.x) * e, b.y + (a.y - b.y) * e, r); }
      return a || b ? screen((a || b).x, (a || b).y, r) : null;
    }
    function place(n, r) { return where(n.c, r); }
    var radius = function (n) { return Math.max(1.5, Math.min(11, 1 + Math.sqrt(n.cap) / 4.5)) * Math.sqrt(Math.min(S.view.k, 3)); };
    function draw() {
      var m = S.map; if (!m) return;
      var d = window.devicePixelRatio || 1, r = cv.getBoundingClientRect(), cs = getComputedStyle(root);
      var v = function (k) { return cs.getPropertyValue(k).trim(); };
      ctx.setTransform(d, 0, 0, d, 0, 0); ctx.clearRect(0, 0, r.width, r.height);
      var old = moving() ? S.from : null, e = old ? eased() : 1;
      var P = m.nodes.map(function (n) { return place(n, r); }), sel = S.sel == null ? null : m.at[S.sel], oldSel = old && S.sel != null ? old.at[S.sel] : null;
      var near = {}; if (sel != null) m.adj[sel].forEach(function (l) { near[l.i] = near[l.j] = 1; });
      var col = {}; PARTS.forEach(function (k) { col[k] = v("--rm-" + k); });
      var isHot = function (l, s) { return s != null && (l.i === s || l.j === s); };
      var shown = function (l, s) { return !S.hidden[l.kind] && l.strength > 0 && (l.rank <= 2 || isHot(l, s)); };
      var lines = [];
      m.links.forEach(function (l) {
        if (!shown(l, sel)) return;
        var before = old && old.key[l.key], stay = before && shown(before, oldSel);
        lines.push({ a: P[l.i], b: P[l.j], kind: l.kind, hot: isHot(l, sel), strength: stay ? before.strength + (l.strength - before.strength) * e : l.strength, alpha: stay ? 1 : e });
      });
      if (old) old.links.forEach(function (l) {
        if (!shown(l, oldSel)) return;
        var after = m.key[l.key]; if (after && shown(after, sel)) return;
        lines.push({ a: where(old.nodes[l.i].c, r), b: where(old.nodes[l.j].c, r), kind: l.kind, hot: isHot(l, oldSel), strength: l.strength, alpha: 1 - e });
      });
      var calm = 1 - quiet();
      ctx.lineCap = "round";
      [false, true].forEach(function (hot) {
        lines.forEach(function (l) {
          if (l.hot !== hot) return;
          ctx.globalAlpha = (S.sel == null ? Math.min(0.8, 0.22 + l.strength) : hot ? 0.95 : 0.07) * l.alpha * (hot ? 1 : calm);
          ctx.strokeStyle = col[l.kind]; ctx.lineWidth = (hot ? 1 : 0.5) + l.strength * (hot ? 5 : 2.4);
          ctx.beginPath(); ctx.moveTo(l.a[0], l.a[1]); ctx.lineTo(l.b[0], l.b[1]); ctx.stroke();
        });
      });
      var band = v("--band"), fg = v("--fg"), muted = v("--muted"), node = v("--rm-node");
      var dot = function (p, n, hot, alpha, big) {
        ctx.globalAlpha = alpha; ctx.beginPath(); ctx.arc(p[0], p[1], radius(n) + (big ? 2 : 0), 0, 6.2832);
        ctx.fillStyle = hot ? fg : node; ctx.fill(); ctx.lineWidth = 1; ctx.strokeStyle = band; ctx.stroke();
      };
      if (old) old.nodes.forEach(function (n) { if (m.at[n.c] == null) dot(where(n.c, r), n, false, (S.sel == null ? 1 : 0.3) * (1 - e), false); });
      m.nodes.forEach(function (n, i) {
        var hot = i === sel || near[i] || i === S.hover;
        dot(P[i], n, hot, (sel == null || hot ? 1 : 0.3) * (old && old.at[n.c] == null ? e : 1), i === sel);
      });
      ctx.globalAlpha = 1;
      var taken = [[0, 0, 250, 110]];
      // Which labels fit is decided where things will come to rest, so that labels do not flicker while they move.
      var F = old ? m.nodes.map(function (n) { return screen(n.x, n.y, r); }) : P;
      var write = function (s, x, y, font, color, force, tx, ty) {
        if (tx == null) { tx = x; ty = y; }
        ctx.font = font; var w = ctx.measureText(s).width, box = [tx - w / 2 - 3, ty - 9, tx + w / 2 + 3, ty + 6];
        if (!force && taken.some(function (b) { return box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1]; })) return;
        taken.push(box); ctx.lineWidth = 3.5; ctx.strokeStyle = band; ctx.lineJoin = "round"; ctx.strokeText(s, x - w / 2, y + 3);
        ctx.fillStyle = color; ctx.fillText(s, x - w / 2, y + 3);
      };
      var sans = v("--sans") || "sans-serif", tick = function (i) { return S.index.companies[m.nodes[i].c][0]; };
      if (sel != null) {
        write(tick(sel), P[sel][0], P[sel][1] - radius(m.nodes[sel]) - 10, "600 13px " + sans, fg, true, F[sel][0], F[sel][1] - radius(m.nodes[sel]) - 10);
        Object.keys(near).forEach(function (i) { i = +i; if (i !== sel) write(tick(i), P[i][0], P[i][1] - radius(m.nodes[i]) - 7, "500 11px " + sans, fg, false, F[i][0], F[i][1] - radius(m.nodes[i]) - 7); });
      } else m.labels.forEach(function (b) {
        var x = b.x, y = b.y, was = old && old.label[b.name]; if (was) { x = was.x + (x - was.x) * e; y = was.y + (y - was.y) * e; }
        var p = screen(x, y, r), f = screen(b.x, b.y, r); write(b.name, p[0], p[1], "500 11.5px " + sans, muted, false, f[0], f[1]);
      });
      m.nodes.forEach(function (n, i) {
        if ((n.cap >= m.big || S.view.k > 2.5) && i !== sel && !near[i]) write(tick(i), P[i][0], P[i][1] - radius(n) - 7, "400 10.5px " + sans, sel == null ? fg : muted, false, F[i][0], F[i][1] - radius(n) - 7);
      });
    }
    function pick(ev) {
      var m = S.map, r = cv.getBoundingClientRect(), x = ev.clientX - r.left, y = ev.clientY - r.top, best = null, bd = 12;
      m.nodes.forEach(function (n, i) { var p = place(n, r), dd = Math.hypot(p[0] - x, p[1] - y) - radius(n); if (dd < bd) { bd = dd; best = i; } });
      return best;
    }
    var drag = null;
    cv.addEventListener("pointerdown", function (e) { drag = { x: e.clientX, y: e.clientY, moved: false }; cv.setPointerCapture(e.pointerId); });
    cv.addEventListener("pointerup", function (e) {
      if (drag && !drag.moved && S.map) { var i = pick(e); select(i == null ? null : S.map.nodes[i].c); }
      drag = null; cv.classList.remove("drag");
    });
    cv.addEventListener("pointermove", function (e) {
      if (!S.map) return;
      if (drag) {
        var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (drag.moved || Math.hypot(dx, dy) > 4) { drag.moved = true; cv.classList.add("drag"); S.view.x += dx; S.view.y += dy; drag.x = e.clientX; drag.y = e.clientY; draw(); }
        return;
      }
      var i = pick(e); if (i !== S.hover) { S.hover = i; draw(); }
      if (i == null) { tip.hidden = true; return; }
      var r = cv.getBoundingClientRect(), c = S.index.companies[S.map.nodes[i].c];
      tip.innerHTML = "<b>" + esc(c[0]) + "</b>" + esc(c[1]); tip.style.left = e.clientX - r.left + "px"; tip.style.top = e.clientY - r.top + "px"; tip.hidden = false;
    });
    cv.addEventListener("pointerleave", function () { tip.hidden = true; if (S.hover != null) { S.hover = null; draw(); } });
    // The page scrolls with the wheel. The map zooms on a pinch, or the wheel with Ctrl or Cmd held, and on a double click.
    function zoom(f, cx, cy) {
      var r = cv.getBoundingClientRect(), k = Math.max(0.7, Math.min(9, S.view.k * f)); f = k / S.view.k;
      var ox = cx - r.left - r.width / 2, oy = cy - r.top - r.height / 2 - 14;
      S.view.x = ox - (ox - S.view.x) * f; S.view.y = oy - (oy - S.view.y) * f; S.view.k = k; draw();
    }
    cv.addEventListener("wheel", function (e) { if (!e.ctrlKey && !e.metaKey) return; e.preventDefault(); zoom(Math.exp(-e.deltaY * 0.01), e.clientX, e.clientY); }, { passive: false });
    cv.addEventListener("dblclick", function (e) { zoom(e.shiftKey ? 0.5 : 2, e.clientX, e.clientY); });

    /* ---- the panel ---- */
    function select(c) { S.sel = c; S.pair = null; draw(); render(); }
    var bar = function (parts) { return '<span class="rm-bar-part">' + parts.map(function (p, k) { return p > 0.004 ? '<i title="' + LABEL[PARTS[k]] + " " + p.toFixed(2) + '" style="width:' + Math.max(2, p * 100) + "%;background:var(--rm-" + PARTS[k] + ')"></i>' : ""; }).join("") + "</span>"; };
    var key = '<div class="rm-key">' + PARTS.map(function (k) { return '<span><i style="background:var(--rm-' + k + ')"></i>' + LABEL[k] + "</span>"; }).join("") + "</div>";
    function render() {
      var m = S.map, C = S.index.companies, h;
      company();
      panel.hidden = !lists && S.sel == null;
      if (panel.hidden) { panel.innerHTML = ""; return; }
      if (S.sel == null) {
        h = "<h3>Strongest links</h3><p>A line links two stocks the risk model expects to move together, apart from the market. Its color shows the reason.</p>" +
          "<h4>As of " + day(m.date) + "</h4>" + key + '<ul class="rm-rows">' + m.top.slice(0, rows).map(function (l) {
            var a = m.nodes[l.i].c, b = m.nodes[l.j].c;
            return '<li><button type="button" class="rm-row" data-a="' + a + '" data-b="' + b + '"><span class="rm-who"><b>' + esc(C[a][0]) + " · " + esc(C[b][0]) + "</b>" + esc(pretty(C[a][3])) + "</span>" +
              '<span class="rm-num">' + l.strength.toFixed(2) + "</span>" + bar(l.parts) + "</button></li>";
          }).join("") + "</ul>";
        panel.innerHTML = h;
        Array.prototype.forEach.call(panel.querySelectorAll("[data-a]"), function (b) { b.onclick = function () { select(+b.dataset.a); openPair(+b.dataset.b); }; });
        return;
      }
      var c = C[S.sel], i = m.at[S.sel];
      h = '<button type="button" class="rm-back">← Whole map</button><h3>' + esc(c[1]) + '</h3><div class="rm-sub">' + esc(c[0]) + " · " + esc(pretty(c[3])) + "</div>";
      if (i == null) h += "<p>Not among the companies the model covered on " + day(m.date) + ".</p>";
      else {
        var n = m.nodes[i], sh = n.share;
        h += '<div class="rm-tiles"><div><b>' + (n.vol * 100).toFixed(1) + "%</b>forecast annual volatility</div>" +
          (sh ? "" : "<div><b>" + Math.round(n.own * 100) + "%</b>of its risk is specific to it</div>") + "</div>";
        if (sh) h += "<h4>How its risk divides</h4>" + riskBar(sh) + "<p>Forecast variance for " + day(m.day) + ", the next trading day." +
          (sh[5] ? " It reports results that day. The jump expected on them is " + sh[5] + "% of the forecast, counted in peers and own." : "") +
          (Math.min.apply(null, sh) < 0 ? " A part below zero is forecast to move against the rest." : "") + "</p>";
        if (lists) h += "<h4>Strongest links</h4>" + key + '<ul class="rm-rows">' + m.adj[i].slice(0, rows).map(function (l) {
            var o = m.nodes[l.i === i ? l.j : l.i].c, open = S.pair && S.pair.b === o;
            return '<li><button type="button" class="rm-row" data-other="' + o + '" aria-expanded="' + !!open + '"><span class="rm-who"><b>' + esc(C[o][0]) + "</b>" + esc(C[o][1]) + "</span>" +
              '<span class="rm-num">' + l.strength.toFixed(2) + "</span>" + bar(l.parts) + "</button>" + (open ? '<div class="rm-ev">' + evidence(l) + "</div>" : "") + "</li>";
          }).join("") + "</ul><p>Link strength is the forecast correlation of the two stocks, excluding the market. Click a link to see what each company sells.</p>";
      }
      panel.innerHTML = h;
      panel.querySelector(".rm-back").onclick = function () { select(null); };
      Array.prototype.forEach.call(panel.querySelectorAll("[data-other]"), function (b) { b.onclick = function () { +b.dataset.other === (S.pair && S.pair.b) ? (S.pair = null, render()) : openPair(+b.dataset.other); }; });
    }
    var shard = function (c) { var n = c % 16, name = "mix-" + (n < 10 ? "0" : "") + n + ".json"; return S.mix[name] || (S.mix[name] = getJSON(name)); };
    function openPair(b) {
      var a = S.sel; S.pair = { b: b, a: null, bb: null, ready: false }; render();
      Promise.all([shard(a), shard(b)]).then(function (d) {
        if (!S.pair || S.pair.b !== b || S.sel !== a) return;
        var asOf = function (list) { var out = null; (list || []).forEach(function (r) { if (r[0] <= S.map.date) out = r; }); return out; };
        S.pair.ra = asOf(d[0][a]); S.pair.rb = asOf(d[1][b]); S.pair.ready = true; render();
        var el = panel.querySelector(".rm-ev"); if (el && el.scrollIntoView) el.parentNode.scrollIntoView({ block: "nearest" });
      }).catch(function () { if (S.pair) { S.pair.ready = true; S.pair.failed = true; render(); } });
    }
    // What a link is made of, largest part first: "0.69 link: 0.41 overlapping sales, 0.22 other."
    function split(l) {
      var parts = PARTS.map(function (k, n) { return [l.parts[n], LABEL[k].toLowerCase()]; }).filter(function (p) { return p[0] >= 0.01; }).sort(function (a, b) { return b[0] - a[0]; });
      return l.strength.toFixed(2) + " link: " + parts.map(function (p) { return p[0].toFixed(2) + " " + p[1]; }).join(", ") + ".";
    }
    function evidence(l) {
      var p = S.pair, C = S.index.companies, m = S.map;
      if (!p.ready) return '<span class="rm-sub">Reading the reports…</span>';
      if (p.failed) return '<span class="rm-sub">Could not load the reports. Try again.</span>';
      var names = function (r) { return r ? r[1].map(function (x) { return x[0]; }) : []; }, both = names(p.ra).filter(function (x) { return names(p.rb).indexOf(x) >= 0; });
      var side = function (c, r) {
        return "<div><b>" + esc(C[c][0]) + "</b> " + (r ? '<span class="rm-sub">annual report public ' + day(r[0]) + "</span>" + r[1].map(function (x) {
          return '<div class="rm-line' + (both.indexOf(x[0]) >= 0 ? " both" : "") + '"><b>' + x[1] + "%</b> " + esc(x[0]) + "</div>" + (x[2] ? "<blockquote>" + esc(x[2]) + "</blockquote>" : "");
        }).join("") : '<div class="rm-sub">No annual report by this date.</div>') + "</div>";
      };
      var deals = (m.deals || []).filter(function (d) { var x = m.nodes[d[0]].c, y = m.nodes[d[1]].c; return (x === S.sel && y === p.b) || (y === S.sel && x === p.b); });
      return deals.map(function (d) { return '<div class="rm-line both"><b>Pending deal</b> ' + esc(d[2]) + " to acquire " + esc(d[3]) + "</div><blockquote>" + esc(d[4]) + "</blockquote>"; }).join("") +
        '<span class="rm-sub">' + split(l) + (both.length ? " Shared lines are in violet." : "") + '</span><div class="rm-cols">' + side(S.sel, p.ra) + side(p.b, p.rb) + "</div>";
    }

    /* ---- one company, day by day ---- */
    // The strip under the map: the selected company's daily returns in the year to the map's date, against the band
    // of two standard deviations the forecast fixed each evening before, and its largest own moves in that year.
    // A map without these files shows no strip.
    var comp = $(".rm-company"), WINDOW = 253, MOVES = 5;
    var bp = function (v, plus) { return (v < 0 ? "−" : plus ? "+" : "") + (Math.abs(v) / 100).toFixed(2); };
    function history(c) {
      S.hist[c] = null;
      (S.days || (S.days = getJSON("days.json"))).then(function (d) { S.dates = d.dates; WINDOW = d.window || WINDOW; MOVES = d.moves || MOVES; return getJSON("days/" + c + ".json"); })
        .then(function (h) { S.hist[c] = h; if (S.sel === c) company(); }, function () { S.hist[c] = false; });
    }
    function company() {
      var c = S.sel, h = c == null ? false : S.hist[c];
      if (h === undefined) history(c);
      if (!h || !S.map) { comp.hidden = true; comp.innerHTML = ""; return; }
      var dates = S.dates, end = -1, lo = 0, hi = dates.length - 1, mid;
      while (lo <= hi) { mid = (lo + hi) >> 1; if (dates[mid] <= S.map.date) { end = mid; lo = mid + 1; } else hi = mid - 1; }
      var from = end - WINDOW + 1, days = [], flags = function (list) { var o = {}; list.forEach(function (t) { o[t] = 1; }); return o; };
      var out = flags(h.out), rel = flags(h.release), name = esc(S.index.companies[c][1]);
      h.runs.forEach(function (r) { for (var k = Math.max(0, from - r[0]); k < r[1].length && r[0] + k <= end; k++) days.push({ t: r[0] + k, ret: r[1][k], sd: r[2][k] }); });
      comp.hidden = false;
      if (!days.length) {
        comp.innerHTML = "<div><h4>Day by day</h4><p>" + (end < 0 ? "The stored run’s daily record begins on " + day(dates[0]) + ", after this map’s date. Move the date forward to see " + name + " day by day."
          : "The stored run has no days for " + name + " in the year to " + day(dates[end]) + ".") + "</p></div>"; return;
      }
      var outside = days.filter(function (d) { return out[d.t]; }).length;
      var moves = h.moves.filter(function (m) { return m[0] >= from && m[0] <= end; }).sort(function (a, b) { return Math.abs(b[2]) / b[3] - Math.abs(a[2]) / a[3]; }).slice(0, MOVES);
      comp.innerHTML = "<div><h4>Day by day</h4><p>" + name + "’s daily returns in the year to " + day(dates[end]) + ", against the band forecast the evening before.</p>" +
        '<div class="rm-chart"></div><div class="rm-swatches"><span><i style="background:var(--muted)"></i>Daily return</span><span><i style="background:var(--rm-mix)"></i>Outside the band</span>' +
        '<span><i style="background:var(--fg);opacity:.16"></i>Two standard deviations either side of zero</span><span><i class="pin"></i>Results day</span></div>' +
        "<p>" + outside + " of " + days.length + " days (" + (outside / days.length * 100).toFixed(1) + "%) fell outside the band. A normal distribution would put 4.6% outside.</p></div>" +
        "<div><h4>Its largest own moves</h4><p>The days its own piece was largest against the size forecast the evening before. In percent.</p>" +
        '<table class="rm-moves"><thead><tr><th>Day</th><th>Return</th><th>From other stocks</th><th>Its own</th><th>Expected</th></tr></thead><tbody>' + moves.map(function (m) {
          return "<tr><td>" + day(dates[m[0]]) + (rel[m[0]] ? "<small>Results day</small>" : "") + "</td><td>" + bp(m[1], true) + "</td><td>" + bp(m[1] - m[2], true) + '</td><td class="own">' + bp(m[2], true) +
            "</td><td>±" + bp(m[3]) + "<small>" + (Math.abs(m[2]) / m[3]).toFixed(1) + " times</small></td></tr>";
        }).join("") + "</tbody></table></div>";
      plot(comp.querySelector(".rm-chart"), days, from, end, out, rel, S.index.companies[c][1] + ": " + outside + " of " + days.length + " daily returns fell outside the band in the year to " + day(dates[end]));
    }
    function plot(el, days, from, end, out, rel, label) {
      var W = Math.max(280, Math.round(el.clientWidth)), H = 220, L = 42, R = 6, T = 14, B = 24, slot = (W - L - R) / WINDOW, top = 0;
      days.forEach(function (d) { top = Math.max(top, Math.abs(d.ret), 2 * d.sd); });
      var step = 10000; [10000, 5000, 2000, 1000, 500, 200, 100, 50].forEach(function (v) { if (top / v <= 2.6) step = v; });
      var x = function (t) { return +(L + (t - from + 0.5) * slot).toFixed(1); }, y = function (v) { return +(T + (H - T - B) * (1 - (v + top) / (2 * top))).toFixed(1); };
      var s = "", v, t, group = [], w = Math.max(1, slot * 0.62);
      for (v = -Math.floor(top / step) * step; v <= top; v += step) s += '<line class="' + (v ? "grid" : "zero") + '" x1="' + L + '" x2="' + (W - R) + '" y1="' + y(v) + '" y2="' + y(v) + '"/>' +
        '<text x="' + (L - 6) + '" y="' + (y(v) + 3.5) + '" text-anchor="end">' + (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v) / 100 + "%</text>";
      // The band is drawn only over the days the company has, so a gap in its history is a gap in the band.
      var close = function () {
        if (!group.length) return;
        var a = group[0], b = group[group.length - 1], up = [(x(a.t) - slot / 2).toFixed(1) + "," + y(2 * a.sd)], down = [(x(b.t) + slot / 2).toFixed(1) + "," + y(-2 * b.sd)];
        group.forEach(function (d) { up.push(x(d.t) + "," + y(2 * d.sd)); });
        up.push((x(b.t) + slot / 2).toFixed(1) + "," + y(2 * b.sd));
        group.slice().reverse().forEach(function (d) { down.push(x(d.t) + "," + y(-2 * d.sd)); });
        down.push((x(a.t) - slot / 2).toFixed(1) + "," + y(-2 * a.sd));
        s += '<polygon class="band" points="' + up.concat(down).join(" ") + '"/>'; group = [];
      };
      days.forEach(function (d, q) { if (q && d.t !== days[q - 1].t + 1) close(); group.push(d); }); close();
      days.forEach(function (d) {
        var a = y(0), b = y(d.ret);
        s += '<rect class="' + (out[d.t] ? "out" : "in") + '" x="' + (x(d.t) - w / 2).toFixed(1) + '" y="' + Math.min(a, b) + '" width="' + w.toFixed(1) + '" height="' + Math.max(1, Math.abs(b - a)).toFixed(1) + '"/>';
        if (rel[d.t]) s += '<path class="pin" d="M' + (x(d.t) - 3.5) + ",1h7l-3.5,7z" + '"/>';
      });
      for (t = Math.max(1, from + 8); t <= end - 8; t++) {
        var mo = +S.dates[t].slice(5, 7);
        if (mo !== +S.dates[t - 1].slice(5, 7) && mo % 3 === 1 && x(t) < W - R - 48) s += '<text x="' + x(t) + '" y="' + (H - 6) + '">' + MONTHS[mo - 1] + " " + S.dates[t].slice(0, 4) + "</text>";
      }
      el.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc(label) + '">' + s + '<line class="at" y1="' + T + '" y2="' + (H - B) + '" visibility="hidden"/></svg><div class="rm-tip" hidden></div>';
      var svg = el.firstChild, at = svg.querySelector(".at"), note = el.lastChild;
      var hide = function () { note.hidden = true; at.setAttribute("visibility", "hidden"); };
      svg.addEventListener("pointermove", function (e) {
        var r = svg.getBoundingClientRect(), px = (e.clientX - r.left) * W / r.width, best = null, gap = slot * 4;
        days.forEach(function (d) { var far = Math.abs(x(d.t) - px); if (far < gap) { gap = far; best = d; } });
        if (!best) return hide();
        at.setAttribute("x1", x(best.t)); at.setAttribute("x2", x(best.t)); at.setAttribute("visibility", "visible");
        note.innerHTML = "<b>" + day(S.dates[best.t]) + "</b>" + (rel[best.t] ? "Results day" : "") + "<br>Return " + bp(best.ret, true) + "%<br>Band ±" + bp(2 * best.sd) + "%";
        note.style.left = Math.max(80, Math.min(r.width - 80, x(best.t) * r.width / W)) + "px"; note.style.top = T * r.height / H + "px"; note.hidden = false;
      });
      svg.addEventListener("pointerleave", hide);
    }
    window.addEventListener("resize", function () { if (!comp.hidden) company(); });

    /* ---- the controls ---- */
    range.addEventListener("input", function () { stop(); show(+range.value, true); });
    function stop() { if (S.playing) hush(0); S.playing = false; $(".rm-play").textContent = "Play"; }
    $(".rm-play").onclick = function () {
      if (S.playing) return stop();
      S.playing = true; this.textContent = "Pause"; hush(1);
      var last = S.index.dates.length - 1, i = S.i >= last ? 0 : S.i + 1;
      (function next() {
        if (!S.playing) return;
        show(i, i !== 0).then(function () { if (i >= last) return stop(); i++; i === 1 ? setTimeout(next, 500) : next(); }, stop);
      })();
    };
    Array.prototype.forEach.call(root.querySelectorAll(".rm-legend button"), function (b) {
      b.onclick = function () { var k = b.dataset.part; S.hidden[k] = !S.hidden[k]; b.setAttribute("aria-pressed", String(!S.hidden[k])); draw(); };
    });
    $(".rm-find").addEventListener("keydown", function (e) {
      if (e.key !== "Enter") return;
      var q = this.value.trim().toLowerCase(); if (!q) return;
      var C = S.index.companies, inMap = function (c) { return S.map.at[c] != null; }, best = -1, score = 0;
      C.forEach(function (c, n) {
        var t = c[0].toLowerCase(), name = c[1].toLowerCase(), s = t === q ? 8 : name === q ? 7 : name.indexOf(q) === 0 ? 5 : t.indexOf(q) === 0 ? 4 : name.indexOf(q) > 0 ? 2 : 0;
        if (s && inMap(n)) s += 0.5; if (s > score) { score = s; best = n; }
      });
      if (best >= 0) { select(best); this.blur(); }
    });

    getJSON("index.json").then(function (index) {
      S.index = index; var n = index.dates.length; range.max = n - 1;
      var years = "", seen = {};
      index.dates.forEach(function (d, i) { var y = d.slice(0, 4); if (!seen[y] && (i === 0 || d.slice(5, 7) <= "03")) { seen[y] = 1; years += '<span style="left:' + (i / (n - 1) * 100).toFixed(2) + '%">' + y + "</span>"; } });
      $(".rm-years").innerHTML = years;
      // Year labels that would run into the one before are left out; the last year is always kept.
      var fit = function () {
        var spans = $(".rm-years").children, end = -1e9, last = spans[spans.length - 1], lastLeft = last.getBoundingClientRect().left;
        Array.prototype.forEach.call(spans, function (el) {
          el.style.visibility = ""; var r = el.getBoundingClientRect();
          if (r.left < end + 8 || (el !== last && r.right > lastLeft - 8)) el.style.visibility = "hidden"; else end = r.right;
        });
      };
      fit(); window.addEventListener("resize", fit); if (document.fonts && document.fonts.ready) document.fonts.ready.then(fit);
      window.addEventListener("resize", size);
      if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", draw);
      return show(n - 1, false).then(function () { size(); if (document.fonts && document.fonts.ready) document.fonts.ready.then(draw); });
    }).catch(function () { panel.innerHTML = "<h3>The map could not be loaded</h3><p>Reload the page to try again.</p>"; });
  }
})();
