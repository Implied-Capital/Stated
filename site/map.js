// The home page's map: every company that has been in the index, on any date since 2016. All of it is public
// record, built by map_data.py into map-data.json: membership by month, the SEC's industry code and name,
// annual revenue, and the day each annual and quarterly report became public.
(function () {
  var root = document.getElementById("econ"); if (!root) return;
  var canvas = root.querySelector("canvas"), ctx = canvas.getContext("2d");
  var DAY = 864e5, MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" "), HUES = [255, 278, 305, 335, 168, 222, 200, 42, 24, 150, 62];
  var $ = function (id) { return document.getElementById(id); };
  var range = $("econ-range"), playBtn = $("econ-play"), panel = $("econ-panel"), find = $("econ-find");

  fetch("map-data.json").then(function (reply) { return reply.json(); }).then(function (data) {
    var T0 = Date.parse(data.start + "T00:00:00Z"), TEND = Math.round((Date.parse(data.through + "T00:00:00Z") - T0) / DAY);
    function date(t) { return new Date(T0 + Math.floor(t) * DAY); }
    function fmt(t) { var d = date(t); return MONTHS[d.getUTCMonth()] + " " + d.getUTCDate() + ", " + d.getUTCFullYear(); }
    function month(t) { var d = date(t); return MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear(); }
    function days(gaps) { var at = 0; return gaps.map(function (gap) { return at += gap; }); }
    var nodes = data.companies.map(function (c) {
      var annual = days(c[7]), reports = annual.map(function (d) { return [d, true]; }).concat(days(c[8]).map(function (d) { return [d, false]; }));
      reports.sort(function (a, b) { return a[0] - b[0]; });
      return { name: c[0], sic: c[1], s: c[2], x: c[3], y: c[4], spans: c[5], sizes: c[6], reports: reports, next: 0, flash: 0, big: false, rr: 0, links: [] };
    });
    // A link is a customer or supplier a company's annual report names, known from the day the report was public.
    var links = (data.links || []).map(function (l) {
      var on = typeof l[1] === "number", link = { a: nodes[l[0]], b: on ? nodes[l[1]] : null, other: on ? nodes[l[1]].name : l[1], kind: l[2], value: l[3], from: l[4], form: l[5], quote: l[6], bend: ((l[0] * 7 + l[4]) % 9 - 4) / 22 };
      link.a.links.push(link); if (link.b && link.b !== link.a) link.b.links.push(link);
      return link;
    });
    var box = data.box, mid = { x: (box[0] + box[2]) / 2, y: (box[1] + box[3]) / 2, z: 1 };

    // ---------- State ----------
    var t = TEND, playing = false, speed = 0, focus = null, hover = null, W = 0, H = 0, scale = 1, panelW = 0;
    var cam = { x: mid.x, y: mid.y, z: 1 }, goal = mid, shown = -1, shownFocus = null, visible = false, last = 0, seeked = true;
    range.max = TEND; range.value = t;
    function span(n) {   // the stretch of membership a company is in on this date, if any
      for (var i = 0; i < n.spans.length; i++) if (n.spans[i][1] <= t && (n.spans[i][2] === null || t < n.spans[i][2])) return n.spans[i];
      return null;
    }
    function nearest(n) {   // for a company outside the index: the stretch it most recently left, or will first join
      var best = n.spans[0]; n.spans.forEach(function (s) { if (s[1] <= t) best = s; }); return best;
    }
    function size(n) {   // by revenue of the last full year a reader on this date would have seen reported
      var d = date(t), year = d.getUTCFullYear() - (d.getUTCMonth() >= 3 ? 1 : 2);
      return 1.3 + 0.17 * n.sizes[Math.max(0, Math.min(n.sizes.length - 1, year - data.first_year))];
    }
    function sx(x) { return (W - panelW) / 2 + (x - cam.x) * scale * cam.z; }
    function sy(y) { return H / 2 + (y - cam.y) * scale * cam.z; }
    function resize() {
      var rect = canvas.getBoundingClientRect(), dpr = Math.min(2, window.devicePixelRatio || 1);
      W = rect.width; H = rect.height; canvas.width = W * dpr; canvas.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      scale = Math.min(W / (box[2] - box[0]), H / (box[3] - box[1]));
    }
    function setFocus(n) {
      focus = n; panelW = n && W > 860 ? 350 : 0;
      if (!n) { goal = mid; return; }
      var x0 = n.x, x1 = n.x, y0 = n.y, y1 = n.y, any = false;
      n.links.forEach(function (l) { if (!l.b || l.from > t) return; var m = l.a === n ? l.b : l.a; any = true; x0 = Math.min(x0, m.x); x1 = Math.max(x1, m.x); y0 = Math.min(y0, m.y); y1 = Math.max(y1, m.y); });
      goal = any ? { x: (x0 + x1) / 2, y: (y0 + y1) / 2, z: Math.max(1.25, Math.min(3.4, (W - panelW) * 0.7 / ((x1 - x0 + 50) * scale), H * 0.7 / ((y1 - y0 + 50) * scale))) } : { x: n.x, y: n.y, z: 3.4 };
    }

    // ---------- Drawing ----------
    function text(str, x, y, font, color) {
      ctx.font = font; ctx.textAlign = "center"; ctx.lineWidth = 4; ctx.strokeStyle = "rgba(11,11,16,0.85)"; ctx.lineJoin = "round";
      ctx.strokeText(str, x, y); ctx.fillStyle = color; ctx.fillText(str, x, y);
    }
    function render(dt, before) {
      ctx.clearRect(0, 0, W, H);
      var z = cam.z, count = 0, labels = [], near = null;
      if (focus) { near = new Set([focus]); focus.links.forEach(function (l) { if (l.b && l.from <= t) { near.add(l.a); near.add(l.b); } }); }
      links.forEach(function (l) {
        if (!l.b || l.from > t || !l.a.on || !l.b.on) return;
        var mine = focus && (l.a === focus || l.b === focus), fresh = Math.max(0, 1 - (t - l.from) / 150);
        var ax = sx(l.a.x), ay = sy(l.a.y), bx = sx(l.b.x), by = sy(l.b.y);
        ctx.beginPath(); ctx.moveTo(ax, ay); ctx.quadraticCurveTo((ax + bx) / 2 - (by - ay) * l.bend, (ay + by) / 2 + (bx - ax) * l.bend, bx, by);
        ctx.lineWidth = (0.8 + 5 * (l.value || 0)) * (mine ? 1.5 : 1);
        ctx.strokeStyle = "rgba(169,139,255," + (mine ? 0.95 : focus ? 0.08 : 0.3 + 0.5 * fresh) + ")"; ctx.stroke();
      });
      nodes.forEach(function (n) {
        var s = span(n), gone = 0;
        // Reports that became public since the last frame flash; after a jump in date, only the past week's show.
        if (seeked) { n.next = 0; while (n.next < n.reports.length && n.reports[n.next][0] <= t) n.next++; n.flash = 0; var lastOne = n.reports[n.next - 1]; if (lastOne && t - lastOne[0] < 6) { n.flash = 0.7; n.big = lastOne[1]; } }
        else while (n.next < n.reports.length && n.reports[n.next][0] <= t) { if (n.reports[n.next][0] > before) { n.flash = 1; n.big = n.reports[n.next][1]; } n.next++; }
        if (!s) {   // a company that has just left fades out
          var left = nearest(n); gone = left[2] !== null && t >= left[2] ? t - left[2] : 99;
          if (gone > 40) { n.on = false; n.rr = 0; return; }
        }
        n.on = !!s; if (s) count++;
        var target = size(n) * scale * Math.pow(z, 0.85) * (s ? 1 : 1 - gone / 40), born = s && s[1] > 0 ? Math.min(1, (t - s[1]) / 40) : 1;
        n.rr = n.rr ? n.rr + (target - n.rr) * Math.min(1, dt * 8) : target;
        var x = sx(n.x), y = sy(n.y), r = Math.max(0.9, n.rr * born);
        n.sx = x; n.sy = y; n.sr = r;
        if (playing) n.flash = Math.max(0, n.flash - dt * 4.5);
        if (x < -40 || x > W + 40 || y < -40 || y > H + 40) return;
        var dim = near && !near.has(n);
        if (n.flash > 0.02 && s) { ctx.beginPath(); ctx.arc(x, y, r + (n.big ? 7 : 3.5) * (0.6 + 0.4 * z), 0, 6.2832); ctx.fillStyle = "rgba(169,139,255," + n.flash * (n.big ? 0.5 : 0.22) * (dim ? 0.3 : 1) + ")"; ctx.fill(); }
        if (born < 1) { ctx.beginPath(); ctx.arc(x, y, r + 16 * born, 0, 6.2832); ctx.strokeStyle = "rgba(255,255,255," + 0.8 * (1 - born) + ")"; ctx.lineWidth = 1; ctx.stroke(); }
        ctx.beginPath(); ctx.arc(x, y, r, 0, 6.2832);
        ctx.fillStyle = n === focus ? "#A98BFF" : !s ? "rgba(242,180,126," + (1 - gone / 40) + ")" : "hsla(" + HUES[n.s] + ",40%," + (74 + 14 * n.flash) + "%," + (dim ? 0.2 : 0.92) + ")"; ctx.fill();
        if (n === hover || n === focus) { ctx.beginPath(); ctx.arc(x, y, r + 4, 0, 6.2832); ctx.strokeStyle = "rgba(255,255,255,0.85)"; ctx.lineWidth = 1; ctx.stroke(); }
        if (s && (n === hover || n === focus || r > 10.5 || (near && near.has(n)))) labels.push([s[0], x, y + r + 13, n === hover || n === focus, dim]);
      });
      seeked = false;
      var fade = Math.max(0, Math.min(1, 2.2 - z));
      if (fade > 0) data.sectors.forEach(function (S) {
        text(S[0].toUpperCase().split("").join(" "), sx(S[1]), sy(S[2] - S[3]) - 10, "500 10.5px 'Geist Mono', ui-monospace, monospace", "rgba(255,255,255," + 0.55 * fade + ")");
      });
      labels.forEach(function (l) { text(l[0], l[1], l[2], (l[3] ? "600 12px" : "500 10.5px") + " 'Geist Mono', ui-monospace, monospace", "rgba(255,255,255," + (l[3] ? 1 : l[4] ? 0.25 : 0.7) + ")"); });
      if (hover && hover !== focus) text(hover.name, hover.sx, hover.sy - hover.sr - 10, "500 12.5px Geist, system-ui, sans-serif", "#fff");
      return count;
    }

    // ---------- The date, the count and the company panel ----------
    function row(parent, cls, str) { var el = document.createElement("div"); el.className = cls; el.textContent = str; parent.appendChild(el); return el; }
    function write(count) {
      var d = Math.floor(t);
      if (d === shown && focus === shownFocus) return;
      shown = d; shownFocus = focus;
      $("econ-year").textContent = date(t).getUTCFullYear(); $("econ-day").textContent = MONTHS[date(t).getUTCMonth()] + " " + date(t).getUTCDate();
      $("econ-count").textContent = count.toLocaleString("en-US") + " companies in the index";
      panel.hidden = !focus; if (!focus) return;
      var s = span(focus), near = s || nearest(focus), list = $("econ-links"), fact;
      list.textContent = "";
      $("econ-name").textContent = focus.name; $("econ-meta").textContent = near[0] + " · " + data.sectors[focus.s][0]; $("econ-asof").textContent = "As of " + date(t).toISOString().slice(0, 10);
      fact = row(list, "fact", ""); row(fact, "say", s ? (s[1] > 0 ? "In the index since " + month(s[1]) + "." : "In the index.") : t < near[1] ? "Not yet in the index. It joins in " + month(near[1]) + "." : "Left the index in " + month(near[2] - 1) + ".");
      if (focus.sic) row(fact, "src", "SEC industry: " + focus.sic);
      var mine = focus.links.filter(function (l) { return l.from <= t; }).sort(function (a, b) { return (b.value || 0) - (a.value || 0) || (b.b ? 1 : 0) - (a.b ? 1 : 0); });
      mine.slice(0, 7).forEach(function (l) {
        var share = l.value ? ", " + +(l.value * 100).toFixed(1) + "% of " + (l.kind === "customer" ? "revenue" : "purchases") : "";
        fact = row(list, "fact new", "");
        row(fact, "say", l.a === focus ? l.other + " is a " + l.kind + share + "." : l.a.name + " names it as a " + l.kind + share + ".");
        row(fact, "src", l.form + " · public " + fmt(l.from)); row(fact, "quote", "“" + (l.quote.length > 190 ? l.quote.slice(0, l.quote.lastIndexOf(" ", 190)) + " …" : l.quote) + "”");
      });
      if (mine.length > 7) row(list, "none", "and " + (mine.length - 7) + " more named customers and suppliers");
      var seen = focus.reports.filter(function (r) { return r[0] <= t; }).slice(mine.length ? -2 : -5).reverse();
      seen.forEach(function (r, i) { fact = row(list, "fact" + (t - r[0] < 6 ? " new" : ""), ""); row(fact, "say", (r[1] ? "Annual report" : "Quarterly report") + (i ? "" : ", the latest")); row(fact, "src", (r[1] ? "10-K" : "10-Q") + " · public " + fmt(r[0])); });
      if (!seen.length) row(list, "none", "No report from it is public yet on this date.");
    }
    function frame(now) {
      var dt = Math.min(0.05, (now - last) / 1000), before = t; last = now;
      if (playing) { t += speed * dt; if (t >= TEND) { t = TEND; stop(); } range.value = t; }
      var k = 1 - Math.exp(-dt * 3.2); cam.x += (goal.x - cam.x) * k; cam.y += (goal.y - cam.y) * k; cam.z += (goal.z - cam.z) * k;
      write(render(dt, before));
      if (visible) requestAnimationFrame(frame);
    }
    function stop() { playing = false; playBtn.textContent = "Play"; }
    function play(from, perSecond) { if (from !== null) { t = from; seeked = true; } speed = perSecond; playing = true; playBtn.textContent = "Pause"; }
    playBtn.addEventListener("click", function () { if (playing) return stop(); play(t >= TEND - 1 ? 0 : null, 150); });
    range.addEventListener("input", function () { stop(); t = +range.value; seeked = true; });
    $("econ-back").addEventListener("click", function () { setFocus(null); });
    find.addEventListener("keydown", function (ev) {
      if (ev.key !== "Enter") return;
      var want = find.value.trim().toUpperCase(), hit = null;
      nodes.forEach(function (n) { var s = span(n); if (s && s[0] === want) hit = n; });
      if (!hit) nodes.forEach(function (n) { if (!hit && n.spans.some(function (s) { return s[0] === want; })) hit = n; });
      find.classList.toggle("miss", !hit && !!want); if (hit) { setFocus(hit); find.blur(); }
    });
    find.addEventListener("input", function () { find.classList.remove("miss"); });
    function under(ev) {
      var rect = canvas.getBoundingClientRect(), x = ev.clientX - rect.left, y = ev.clientY - rect.top, best = null, bd = 1e9;
      nodes.forEach(function (n) { if (!n.on) return; var dd = Math.hypot(n.sx - x, n.sy - y) - n.sr; if (dd < 8 && dd < bd) { bd = dd; best = n; } });
      return best;
    }
    canvas.addEventListener("mousemove", function (ev) { hover = under(ev); canvas.style.cursor = hover ? "pointer" : "default"; });
    canvas.addEventListener("mouseleave", function () { hover = null; });
    canvas.addEventListener("click", function (ev) { setFocus(under(ev)); });
    new ResizeObserver(resize).observe(canvas);
    resize();
    // It draws only while on screen, and the first time it is seen it runs from 2016 to the latest day.
    var first = true, still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    new IntersectionObserver(function (entries) {
      var was = visible; visible = entries[0].isIntersecting;
      if (visible && first && entries[0].intersectionRatio > 0.45) { first = false; if (!still) play(0, TEND / 18); }
      if (visible && !was) { last = performance.now(); requestAnimationFrame(frame); }
    }, { threshold: [0, 0.5] }).observe(canvas);
  });
})();
