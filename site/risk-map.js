/* The risk map: which companies the risk model's forecast ties together on a date, and what names each tie.
   It fills every <div class="rm" data-src="risk-map/">. The files it reads are written by risk_map.py; nothing
   here is invented or estimated in the page. data-rows sets how many rows the lists show. */
(function () {
  "use strict";
  var PARTS = ["industry", "style", "mix", "deal", "unnamed"];
  var LABEL = { industry: "Same industry", style: "Shared traits", mix: "Overlapping sales", deal: "Pending deal", unnamed: "Nothing names it" };
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); };
  var pretty = function (s) { s = String(s).replace(/_/g, " "); return s.charAt(0).toUpperCase() + s.slice(1); };
  var day = function (d) { return MONTHS[+d.slice(5, 7) - 1] + " " + +d.slice(8, 10) + ", " + d.slice(0, 4); };

  Array.prototype.forEach.call(document.querySelectorAll(".rm"), start);

  function start(root) {
    var src = root.getAttribute("data-src") || "risk-map/", rows = +root.getAttribute("data-rows") || 10;
    root.innerHTML =
      '<div class="rm-stage"><canvas role="img" aria-label="A map of about a thousand companies. Each sits near the companies its stock is forecast to move with, and lines join the most strongly tied, colored by what accounts for the tie."></canvas>' +
      '<div class="rm-hud"><b></b><span></span><div></div></div><div class="rm-tip" hidden></div></div>' +
      '<aside class="rm-panel" aria-live="polite"></aside>' +
      '<div class="rm-bar"><button type="button" class="rm-play">Play</button>' +
      '<div class="rm-track"><input type="range" min="0" max="0" step="1" value="0" aria-label="Date"><div class="rm-years" aria-hidden="true"></div></div>' +
      '<div class="rm-legend">' + PARTS.map(function (k) { return '<button type="button" aria-pressed="true" data-part="' + k + '"><i style="background:var(--rm-' + k + ')"></i>' + LABEL[k] + "</button>"; }).join("") + "</div>" +
      '<input class="rm-find" type="search" placeholder="Find a company or ticker" aria-label="Find a company or ticker"></div>';
    var $ = function (q) { return root.querySelector(q); };
    var cv = $("canvas"), ctx = cv.getContext("2d"), panel = $(".rm-panel"), range = $(".rm-track input"), tip = $(".rm-tip");
    var S = { index: null, maps: {}, map: null, from: null, t: 1, sel: null, pair: null, hover: null, hidden: {}, view: { k: 1, x: 0, y: 0 }, playing: false, mix: {} };
    var getJSON = function (name) { return fetch(src + name).then(function (r) { if (!r.ok) throw new Error(name); return r.json(); }); };

    function loadMap(date) {
      if (S.maps[date]) return Promise.resolve(S.maps[date]);
      return getJSON(date + ".json").then(function (m) {
        m.nodes = m.nodes.map(function (a) { return { c: a[0], x: a[1] / 1000, y: a[2] / 1000, cap: a[3], vol: a[4] / 1000, own: a[5] / 100 }; });
        m.at = {}; m.nodes.forEach(function (n, i) { m.at[n.c] = i; });
        m.adj = m.nodes.map(function () { return []; });
        m.links = m.links.map(function (a) {
          var l = { i: a[0], j: a[1], parts: a.slice(2, 7).map(function (v) { return v / 100; }), overlap: a[7] / 100, common: a[8], rank: 99 };
          l.strength = l.parts.reduce(function (s, v) { return s + v; }, 0);
          var b = 0; for (var p = 1; p < 5; p++) if (l.parts[p] > l.parts[b]) b = p; l.kind = PARTS[b];
          m.adj[l.i].push(l); m.adj[l.j].push(l); return l;
        });
        m.adj.forEach(function (a) { a.sort(function (p, q) { return q.strength - p.strength; }).forEach(function (l, r) { l.rank = Math.min(l.rank, r); }); });
        var caps = m.nodes.map(function (n) { return n.cap; }).sort(function (a, b) { return b - a; });
        m.big = caps[Math.min(60, caps.length - 1)];
        var by = {}; m.nodes.forEach(function (n) { var k = S.index.companies[n.c][3]; (by[k] = by[k] || []).push(n); });
        var mid = function (a) { a = a.slice().sort(function (p, q) { return p - q; }); return a[a.length >> 1]; };
        m.labels = Object.keys(by).filter(function (k) { return by[k].length >= 12; }).map(function (k) {
          return { name: pretty(k), x: mid(by[k].map(function (n) { return n.x; })), y: mid(by[k].map(function (n) { return n.y; })) }; });
        m.unnamed = m.links.filter(function (l) { return l.common === 0 && !(l.overlap > 0) && l.parts[4] >= 0.12 && l.parts[4] >= l.strength / 2; }).sort(function (a, b) { return b.parts[4] - a.parts[4]; });
        return (S.maps[date] = m);
      });
    }

    function show(i, animate) {
      var date = S.index.dates[i];
      return loadMap(date).then(function (m) {
        S.from = animate && S.map && S.map !== m ? S.map : null; S.map = m; S.t = S.from ? 0 : 1; S.i = i; range.value = i;
        $(".rm-hud b").textContent = date.slice(0, 4); $(".rm-hud span").textContent = day(date).replace(/, \d+$/, "");
        $(".rm-hud div").textContent = m.nodes.length.toLocaleString() + " companies";
        render();
        if (S.from) { var t0 = performance.now(); (function step(now) { S.t = Math.min(1, (now - t0) / 520); draw(); if (S.t < 1 && S.map === m) requestAnimationFrame(step); })(t0); } else draw();
      });
    }

    /* ---- the map ---- */
    function size() { var r = cv.getBoundingClientRect(), d = window.devicePixelRatio || 1; cv.width = r.width * d; cv.height = r.height * d; draw(); }
    function place(n, r) {
      var x = n.x, y = n.y;
      if (S.t < 1 && S.from) { var o = S.from.at[n.c]; if (o != null) { var e = S.t * S.t * (3 - 2 * S.t), p = S.from.nodes[o]; x = p.x + (x - p.x) * e; y = p.y + (y - p.y) * e; } }
      var s = Math.min(r.width / 2.25, r.height / 2.15) * S.view.k;
      return [r.width / 2 + S.view.x + x * s, r.height / 2 + 14 + S.view.y - y * s];
    }
    var radius = function (n) { return Math.max(1.5, Math.min(11, 1 + Math.sqrt(n.cap) / 4.5)) * Math.sqrt(Math.min(S.view.k, 3)); };
    function draw() {
      var m = S.map; if (!m) return;
      var d = window.devicePixelRatio || 1, r = cv.getBoundingClientRect(), cs = getComputedStyle(root);
      var v = function (k) { return cs.getPropertyValue(k).trim(); };
      ctx.setTransform(d, 0, 0, d, 0, 0); ctx.clearRect(0, 0, r.width, r.height);
      var P = m.nodes.map(function (n) { return place(n, r); }), sel = S.sel == null ? null : m.at[S.sel];
      var near = {}; if (sel != null) m.adj[sel].forEach(function (l) { near[l.i] = near[l.j] = 1; });
      var col = {}; PARTS.forEach(function (k) { col[k] = v("--rm-" + k); });
      var fade = S.from ? S.t : 1;
      ctx.lineCap = "round";
      [0, 1].forEach(function (pass) {
        m.links.forEach(function (l) {
          if (S.hidden[l.kind] || l.strength <= 0) return;
          var hot = sel != null && (l.i === sel || l.j === sel);
          if ((pass === 1) !== hot || (!hot && l.rank > 2)) return;
          ctx.globalAlpha = (sel == null ? Math.min(0.8, 0.22 + l.strength) : hot ? 0.95 : 0.07) * fade;
          ctx.strokeStyle = col[l.kind]; ctx.lineWidth = (hot ? 1 : 0.5) + l.strength * (hot ? 5 : 2.4);
          ctx.beginPath(); ctx.moveTo(P[l.i][0], P[l.i][1]); ctx.lineTo(P[l.j][0], P[l.j][1]); ctx.stroke();
        });
      });
      var band = v("--band"), fg = v("--fg"), muted = v("--muted"), node = v("--rm-node");
      m.nodes.forEach(function (n, i) {
        var hot = i === sel || near[i] || i === S.hover;
        ctx.globalAlpha = (sel == null || hot ? 1 : 0.3) * (S.from && S.from.at[n.c] == null ? fade : 1);
        ctx.beginPath(); ctx.arc(P[i][0], P[i][1], radius(n) + (i === sel ? 2 : 0), 0, 6.2832);
        ctx.fillStyle = hot ? fg : node; ctx.fill(); ctx.lineWidth = 1; ctx.strokeStyle = band; ctx.stroke();
      });
      ctx.globalAlpha = 1;
      var taken = [[0, 0, 250, 110]];
      var write = function (s, x, y, font, color, force) {
        ctx.font = font; var w = ctx.measureText(s).width, box = [x - w / 2 - 3, y - 9, x + w / 2 + 3, y + 6];
        if (!force && taken.some(function (b) { return box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1]; })) return;
        taken.push(box); ctx.lineWidth = 3.5; ctx.strokeStyle = band; ctx.lineJoin = "round"; ctx.strokeText(s, x - w / 2, y + 3);
        ctx.fillStyle = color; ctx.fillText(s, x - w / 2, y + 3);
      };
      var sans = v("--sans") || "sans-serif", tick = function (i) { return S.index.companies[m.nodes[i].c][0]; };
      if (sel != null) {
        write(tick(sel), P[sel][0], P[sel][1] - radius(m.nodes[sel]) - 10, "600 13px " + sans, fg, true);
        Object.keys(near).forEach(function (i) { i = +i; if (i !== sel) write(tick(i), P[i][0], P[i][1] - radius(m.nodes[i]) - 7, "500 11px " + sans, fg); });
      } else m.labels.forEach(function (b) { var p = place(b, r); write(b.name, p[0], p[1], "500 11.5px " + sans, muted); });
      m.nodes.forEach(function (n, i) {
        if ((n.cap >= m.big || S.view.k > 2.5) && i !== sel && !near[i]) write(tick(i), P[i][0], P[i][1] - radius(n) - 7, "400 10.5px " + sans, sel == null ? fg : muted);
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
      if (S.sel == null) {
        h = "<h3>Links that nothing names</h3><p>A line joins two companies whose stocks the risk model expects to move together over the next 21 days, " +
          "beyond what the market does to both. Returns give the link its size. Its color says what accounts for it.</p>" +
          (m.unnamed.length ? "<p>These pairs are tied in the forecast as of " + day(m.date) + ", and no industry code, shared trait or overlap in what they sell accounts for most of it. Each is a question for the documents.</p>"
            : "<p>As of " + day(m.date) + " the forecast has no strong link between companies in different sectors that is left without a name. Later dates do.</p>") +
          '<ul class="rm-rows">' + m.unnamed.slice(0, rows).map(function (l) {
            var a = m.nodes[l.i].c, b = m.nodes[l.j].c;
            return '<li><button type="button" class="rm-row pairs" data-a="' + a + '" data-b="' + b + '"><span class="rm-who"><b>' + esc(C[a][0]) + " · " + esc(C[b][0]) + "</b><span>" + esc(pretty(C[a][3])) + " and " + esc(C[b][3].replace(/_/g, " ")) + '</span></span><span class="rm-num">' + l.strength.toFixed(2) + "</span></button></li>";
          }).join("") + "</ul>";
        panel.innerHTML = h;
        Array.prototype.forEach.call(panel.querySelectorAll("[data-a]"), function (b) { b.onclick = function () { select(+b.dataset.a); openPair(+b.dataset.b); }; });
        return;
      }
      var c = C[S.sel], i = m.at[S.sel];
      h = '<button type="button" class="rm-back">← Whole map</button><h3>' + esc(c[1]) + '</h3><div class="rm-sub">' + esc(c[0]) + " · " + esc(pretty(c[3])) + "</div>";
      if (i == null) h += "<p>Not among the companies the model covered on " + day(m.date) + ".</p>";
      else {
        var n = m.nodes[i];
        h += '<div class="rm-tiles"><div><b>' + Math.round(n.vol * 100) + "%</b>forecast volatility a year, as of " + day(m.date) + "</div>" +
          "<div><b>" + Math.round(n.own * 100) + "%</b>of its risk is its own: no other stock's return explains it</div></div>" +
          "<h4>Its strongest links</h4>" + key + '<ul class="rm-rows">' + m.adj[i].slice(0, rows).map(function (l) {
            var o = m.nodes[l.i === i ? l.j : l.i].c, open = S.pair && S.pair.b === o;
            return '<li><button type="button" class="rm-row" data-other="' + o + '" aria-expanded="' + !!open + '"><span class="rm-who"><b>' + esc(C[o][0]) + "</b>" + esc(C[o][1]) + "</span>" +
              '<span class="rm-num">' + l.strength.toFixed(2) + "</span>" + bar(l.parts) + "</button>" + (open ? '<div class="rm-ev">' + evidence(l) + "</div>" : "") + "</li>";
          }).join("") + "</ul><p>A link is the forecast correlation of the two stocks with the market's move taken out of both. Choose one to see what each company sells, in its own words.</p>";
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
    function evidence(l) {
      var p = S.pair, C = S.index.companies, m = S.map;
      if (!p.ready) return '<span class="rm-sub">Reading the reports…</span>';
      if (p.failed) return '<span class="rm-sub">The reports could not be loaded. Try again.</span>';
      var names = function (r) { return r ? r[1].map(function (x) { return x[0]; }) : []; }, both = names(p.ra).filter(function (x) { return names(p.rb).indexOf(x) >= 0; });
      var side = function (c, r) {
        return "<div><b>" + esc(C[c][0]) + "</b> " + (r ? '<span class="rm-sub">annual report public ' + day(r[0]) + "</span>" + r[1].map(function (x) {
          return '<div class="rm-line' + (both.indexOf(x[0]) >= 0 ? " both" : "") + '"><b>' + x[1] + "%</b> " + esc(x[0]) + "</div>" + (x[2] ? "<blockquote>" + esc(x[2]) + "</blockquote>" : "");
        }).join("") : '<div class="rm-sub">No annual report read for it by this date.</div>') + "</div>";
      };
      var deals = (m.deals || []).filter(function (d) { var x = m.nodes[d[0]].c, y = m.nodes[d[1]].c; return (x === S.sel && y === p.b) || (y === S.sel && x === p.b); });
      return deals.map(function (d) { return '<div class="rm-line both"><b>Pending deal</b> ' + esc(d[2]) + " to acquire " + esc(d[3]) + "</div><blockquote>" + esc(d[4]) + "</blockquote>"; }).join("") +
        '<span class="rm-sub">' + (both.length ? "Both sell the lines marked in violet." : "The reports show no business line in common.") + '</span><div class="rm-cols">' + side(S.sel, p.ra) + side(p.b, p.rb) + "</div>";
    }

    /* ---- the controls ---- */
    range.addEventListener("input", function () { stop(); show(+range.value, true); });
    function stop() { S.playing = false; $(".rm-play").textContent = "Play"; }
    $(".rm-play").onclick = function () {
      if (S.playing) return stop();
      S.playing = true; this.textContent = "Pause";
      var last = S.index.dates.length - 1, i = S.i >= last ? 0 : S.i + 1;
      (function next() {
        if (!S.playing) return;
        show(i, i !== 0).then(function () { if (i >= last) return stop(); i++; setTimeout(next, 820); }, stop);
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
      window.addEventListener("resize", size);
      if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", draw);
      return show(n - 1, false).then(function () { size(); if (document.fonts && document.fonts.ready) document.fonts.ready.then(draw); });
    }).catch(function () { panel.innerHTML = "<h3>The map could not be loaded</h3><p>Reload the page to try again.</p>"; });
  }
})();
