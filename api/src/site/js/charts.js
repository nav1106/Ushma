/* charts.js: every drawing is hand-made SVG or HTML. No chart library. */
(function () {
  "use strict";
  var M = window.MHW;
  var esc = M.esc;

  function cssRgb(name) {
    var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim(), m = /^#([0-9a-f]{6})$/i.exec(v);
    return m ? [0, 2, 4].map(function (i) { return parseInt(m[1].substr(i, 2), 16); }) : [128, 128, 128];
  }
  function anomColor(a, pal) {
    if (a == null) return "transparent";
    var t = Math.max(-1, Math.min(1, a / 2)), from = t < 0 ? pal.cold : pal.hot, k = Math.abs(t);
    return "rgb(" + pal.mid.map(function (m, i) { return Math.round(m + (from[i] - m) * k); }).join(",") + ")";
  }
  M.palette = function () { return { cold: cssRgb("--cold"), mid: cssRgb("--mid"), hot: cssRgb("--hot") }; };
  M.scaleGradient = function () { var p = M.palette(); return "linear-gradient(to right, rgb(" + p.cold + "), rgb(" + p.mid + "), rgb(" + p.hot + "))"; };

  // ---------- dial (the sea temperature, with the anomaly as an arc from zero) ----------
  function pt(a, r) { var rad = a * Math.PI / 180; return [100 + r * Math.cos(rad), 100 + r * Math.sin(rad)]; }
  function arc(a0, a1, r) {
    var p0 = pt(a0, r), p1 = pt(a1, r);
    return "M" + p0[0].toFixed(2) + " " + p0[1].toFixed(2) + " A" + r + " " + r + " 0 " + (Math.abs(a1 - a0) > 180 ? 1 : 0) + " " + (a1 > a0 ? 1 : 0) + " " + p1[0].toFixed(2) + " " + p1[1].toFixed(2);
  }
  M.dial = function (st) {
    var ang = function (v) { return 135 + 270 * (Math.max(-2, Math.min(2, v)) + 2) / 4; };
    var out = '<svg class="dial" viewBox="0 0 200 200" role="img" aria-label="' + esc(st.name) + ": sea temperature " + (st.sst != null ? st.sst.toFixed(1) : "unknown") + " degrees, " + M.sign(st.anom) + ' degrees compared with usual">';
    out += '<path d="' + arc(135, 405, 78) + '" fill="none" stroke="rgb(255 255 255/.24)" stroke-width="10" stroke-linecap="round"/>';
    if (st.anom != null) {
      out += '<path class="dial__val" pathLength="1" d="' + arc(270, ang(st.anom), 78) + '" fill="none" stroke="#fff" stroke-width="10" stroke-linecap="round"/>';
      var d = pt(ang(st.anom), 78); out += '<circle cx="' + d[0].toFixed(1) + '" cy="' + d[1].toFixed(1) + '" r="9" fill="#fff" stroke="rgb(0 0 0/.3)" stroke-width="1.5"/>';
    }
    if (st.threshold != null) { var a = pt(ang(st.threshold), 66), b = pt(ang(st.threshold), 90); out += '<line x1="' + a[0].toFixed(1) + '" y1="' + a[1].toFixed(1) + '" x2="' + b[0].toFixed(1) + '" y2="' + b[1].toFixed(1) + '" stroke="#fff" stroke-width="2" stroke-dasharray="2 2"/>'; }
    out += '<text x="100" y="108" text-anchor="middle" font-size="46" font-weight="700">' + (st.sst != null ? st.sst.toFixed(1) + "°" : "n/a") + "</text>";
    out += '<text x="100" y="132" text-anchor="middle" font-size="14" opacity=".92">' + M.sign(st.anom) + " vs usual</text>";
    out += '<text x="38" y="186" text-anchor="middle" font-size="11" opacity=".8">−2</text><text x="162" y="186" text-anchor="middle" font-size="11" opacity=".8">+2</text></svg>';
    return out;
  };

  // ---------- risk pills ----------
  M.pill = function (id, h) {
    var s = (M.D.scores[id] || {})[h];
    if (!s) return '<div class="pill pill--off"><span class="pill__when">' + M.WHEN_PILL[h] + '</span><span class="pill__bar"></span><span class="pill__val">n/a</span></div>';
    var p = Math.max(0, Math.min(1, s.probability)), c = Math.max(0, Math.min(1, s.cutoff));
    var cls = s.onset_alert ? " pill--alert" : s.heatwave_now ? " pill--off" : "";
    var title = M.WHEN[h] + ": score " + p.toFixed(2) + ", alert level " + c.toFixed(2) + (s.onset_alert ? ". Alert." : s.heatwave_now ? ". Already in a heatwave." : ". Below the alert level.");
    return '<div class="pill' + cls + '" title="' + esc(title) + '"><span class="pill__when">' + M.WHEN_PILL[h] + '</span><span class="pill__bar"><span class="pill__fill" style="height:' + (p * 100) + '%"></span><span class="pill__tick" style="bottom:' + (c * 100) + '%"></span></span><span class="pill__val">' + p.toFixed(2) + "</span></div>";
  };

  // ---------- gauge (score against alert level) ----------
  M.gauge = function (s) {
    var p = Math.max(0, Math.min(1, s.probability)), c = Math.max(0, Math.min(1, s.cutoff)), alert = !!s.onset_alert;
    var sc = p < 0.1 ? "gauge__label--left" : p > 0.9 ? "gauge__label--right" : "", cl = c < 0.1 ? "gauge__label--left" : c > 0.9 ? "gauge__label--right" : "";
    return '<div class="gauge" role="img" aria-label="Risk score ' + p.toFixed(2) + ", alert level " + c.toFixed(2) + ' on a scale from 0 to 1"><div class="gauge__track"><div class="gauge__zone" style="width:' + (100 - c * 100) + '%"></div></div>' +
      '<div class="gauge__tick" style="left:' + c * 100 + '%"></div><div class="gauge__dot' + (alert ? " gauge__dot--alert" : "") + '" style="left:' + p * 100 + '%"></div>' +
      '<div class="gauge__label gauge__label--score ' + sc + '" style="left:' + p * 100 + '%">score ' + p.toFixed(2) + '</div><div class="gauge__label gauge__label--cut ' + cl + '" style="left:' + c * 100 + '%">alert level ' + c.toFixed(2) + "</div></div>";
  };

  // ---------- tiny line (anomaly over recent days) ----------
  M.spark = function (vals, w, h) {
    w = w || 120; h = h || 40;
    var v = vals.filter(function (x) { return x != null; }); if (v.length < 2) return "";
    var lo = Math.min.apply(null, v.concat([-0.5])), hi = Math.max.apply(null, v.concat([0.5])), n = vals.length, d = "", pen = false;
    var Y = function (a) { return 2 + (hi - a) / (hi - lo) * (h - 4); };
    vals.forEach(function (a, i) { if (a == null) { pen = false; return; } d += (pen ? "L" : "M") + (i / (n - 1) * w).toFixed(1) + " " + Y(a).toFixed(1); pen = true; });
    return '<svg viewBox="0 0 ' + w + " " + h + '" aria-hidden="true" preserveAspectRatio="none"><line class="spark-zero" x1="0" x2="' + w + '" y1="' + Y(0).toFixed(1) + '" y2="' + Y(0).toFixed(1) + '"/><path class="spark" d="' + d + '"/></svg>';
  };

  // ---------- axis helpers ----------
  function niceStep(span, target) {
    var raw = span / target, mag = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / mag;
    return (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * mag;
  }
  function monthTicks(d0, d1, W, m, minGap) {
    var out = [], last = -1e9; // d0,d1 are day numbers
    for (var d = d0; d <= d1; d++) {
      var iso = M.isoOf(d); if (iso.slice(8) !== "01") continue;
      var x = m.l + (d - d0) / Math.max(1, d1 - d0) * (W - m.l - m.r);
      if (x - last < minGap || x < m.l + 12) continue; last = x;
      var label = new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", { month: "short", timeZone: "UTC" }) + (iso.slice(5, 7) === "01" ? " " + iso.slice(0, 4) : "");
      out.push({ x: x, label: label });
    }
    return out;
  }

  // ---------- line chart: one or several regions ----------
  // cfg: { series:[{id,name,color,dates,values,prov}], thr, rails:[{color,spans}], shade, unit, zero }
  M.lineChart = function (box, keyBox, tableBox, cfg) {
    var S = cfg.series.filter(function (s) { return s.dates.length; });
    if (!S.length) { box.innerHTML = '<div class="msg"><b>No data in this period.</b>Choose another period or region.</div>'; keyBox.innerHTML = ""; tableBox.innerHTML = ""; return; }
    var W = Math.max(300, box.clientWidth || 700), H = W < 520 ? 270 : W > 900 ? 380 : 340, many = S.length > 1;
    var rails = cfg.rails || [], railH = rails.length ? rails.length * 8 + 6 : 0;
    var m = { l: 40, r: many && W > 560 ? 96 : 14, t: 12, b: 26 + railH };
    var iw = W - m.l - m.r, ih = H - m.t - m.b;
    var d0 = Infinity, d1 = -Infinity, lo = Infinity, hi = -Infinity;
    S.forEach(function (s) { s.days = s.dates.map(M.day); d0 = Math.min(d0, s.days[0]); d1 = Math.max(d1, s.days[s.days.length - 1]); s.values.forEach(function (v) { if (v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }); });
    if (cfg.thr != null) { hi = Math.max(hi, cfg.thr * 1.25); }
    if (cfg.zero) { lo = Math.min(lo, -0.5); hi = Math.max(hi, 0.5); }
    if (!isFinite(lo)) { lo = 0; hi = 1; }
    var step = niceStep(hi - lo, 5), y0 = Math.floor(lo / step) * step, y1 = Math.ceil(hi / step) * step; if (y1 === y0) y1 = y0 + step;
    var X = function (d) { return m.l + (d - d0) / Math.max(1, d1 - d0) * iw; };
    var Y = function (v) { return m.t + (y1 - v) / (y1 - y0) * ih; };
    var dec = step < 1 ? (step < 0.1 ? 2 : 1) : 0;

    var g = ['<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc(cfg.label) + '. A table of the plotted values follows the chart.">'];
    for (var v = y0; v <= y1 + step / 1e3; v += step) {
      g.push('<line class="' + (cfg.zero && Math.abs(v) < step / 1e3 ? "zero-line" : "grid-line") + '" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + Y(v).toFixed(1) + '" y2="' + Y(v).toFixed(1) + '"/>');
      g.push('<text x="' + (m.l - 6) + '" y="' + (Y(v) + 4).toFixed(1) + '" text-anchor="end">' + (cfg.zero ? M.sign(v, dec).replace("+0", "0") : v.toFixed(dec)) + "</text>");
    }
    monthTicks(d0, d1, W, m, 48).forEach(function (t) { g.push('<line class="grid-line" x1="' + t.x + '" x2="' + t.x + '" y1="' + (m.t + ih) + '" y2="' + (m.t + ih + 4) + '"/><text x="' + t.x + '" y="' + (H - m.b + 18) + '" text-anchor="middle">' + t.label + "</text>"); });
    if (cfg.shade) cfg.shade.forEach(function (e) {
      var a = M.day(e.start), b = M.day(e.end); if (b < d0 || a > d1) return; a = Math.max(a, d0); b = Math.min(b, d1);
      g.push('<rect class="span" fill="var(--hot)" x="' + (X(a) - 0.5 * iw / Math.max(1, d1 - d0)).toFixed(1) + '" y="' + m.t + '" width="' + Math.max(2, (b - a + 1) * iw / Math.max(1, d1 - d0)).toFixed(1) + '" height="' + ih + '"/>');
    });
    rails.forEach(function (r, i) {
      var y = m.t + ih + 26 - 8 + i * 8 + 4;
      r.spans.forEach(function (e) {
        var a = M.day(e.start), b = M.day(e.end); if (b < d0 || a > d1) return; a = Math.max(a, d0); b = Math.min(b, d1);
        g.push('<rect x="' + X(a).toFixed(1) + '" y="' + y + '" width="' + Math.max(2, (b - a + 1) * iw / Math.max(1, d1 - d0)).toFixed(1) + '" height="5" rx="2" fill="' + r.color + '"/>');
      });
    });
    if (cfg.thr != null) g.push('<line class="thr-line" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + Y(cfg.thr).toFixed(1) + '" y2="' + Y(cfg.thr).toFixed(1) + '"/><text class="thr-label" x="' + (m.l + 6) + '" y="' + (Y(cfg.thr) - 6).toFixed(1) + '">threshold now ' + M.sign(cfg.thr, 2) + " °C</text>");

    var hasProv = false;
    S.forEach(function (s) {
      var n = s.days.length, fp = n; while (fp > 0 && s.prov[fp - 1]) fp--;
      var path = function (from, to) { var p = "", pen = false; for (var i = from; i < to; i++) { if (s.values[i] == null) { pen = false; continue; } p += (pen ? "L" : "M") + X(s.days[i]).toFixed(1) + " " + Y(s.values[i]).toFixed(1); pen = true; } return p; };
      g.push('<path class="line" stroke="' + s.color + '" d="' + path(0, Math.max(fp, 1)) + '"/>');
      if (fp < n) { hasProv = true; g.push('<path class="line line--prov" stroke="' + s.color + '" d="' + path(Math.max(fp - 1, 0), n) + '"/>'); }
      var lastV = null, li = n - 1; while (li >= 0 && s.values[li] == null) li--; if (li >= 0) lastV = s.values[li];
      if (many && m.r > 50 && lastV != null) { var ly = Y(lastV); s.ly = ly; }
    });
    // end labels, nudged apart when they would overlap
    if (many && m.r > 50) {
      var labs = S.filter(function (s) { return s.ly != null; }).sort(function (a, b) { return a.ly - b.ly; });
      for (var i = 1; i < labs.length; i++) if (labs[i].ly - labs[i - 1].ly < 14) labs[i].ly = labs[i - 1].ly + 14;
      labs.forEach(function (s) { g.push('<text class="end-label" x="' + (W - m.r + 8) + '" y="' + (s.ly + 4).toFixed(1) + '" fill="var(--ink)">' + esc(s.name) + "</text>"); });
    }
    g.push('<line class="xhair" id="xh" y1="' + m.t + '" y2="' + (m.t + ih) + '" style="display:none"/><g id="xd"></g></svg>');
    box.innerHTML = g.join("");

    var svg = box.querySelector("svg"), xh = svg.querySelector("#xh"), xd = svg.querySelector("#xd");
    S.forEach(function (s) { s.map = {}; s.days.forEach(function (d, i) { s.map[d] = i; }); });
    function move(ev) {
      var r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) / r.width * W;
      var d = Math.max(d0, Math.min(d1, Math.round(d0 + (px - m.l) / iw * (d1 - d0))));
      var rows = [], dots = "";
      S.forEach(function (s) {
        var i = s.map[d]; if (i == null || s.values[i] == null) return;
        rows.push('<span class="sw" style="background:' + s.color + '"></span>' + (many ? esc(s.name) + " " : "") + cfg.fmt(s.values[i]) + (s.prov[i] ? " (provisional)" : ""));
        dots += '<circle class="dot" r="5" cx="' + X(d).toFixed(1) + '" cy="' + Y(s.values[i]).toFixed(1) + '" fill="' + s.color + '"/>';
      });
      if (!rows.length) { xh.style.display = "none"; xd.innerHTML = ""; return M.untip(); }
      xh.style.display = ""; xh.setAttribute("x1", X(d)); xh.setAttribute("x2", X(d)); xd.innerHTML = dots;
      var inside = cfg.insideNote ? cfg.insideNote(M.isoOf(d)) : "";
      M.tip(ev.clientX, ev.clientY, "<b>" + M.fmtDate(M.isoOf(d)) + "</b>" + rows.join("<br>") + inside);
    }
    function out() { xh.style.display = "none"; xd.innerHTML = ""; M.untip(); }
    svg.addEventListener("pointermove", move); svg.addEventListener("pointerdown", move); svg.addEventListener("pointerleave", out);

    var key = S.map(function (s) { return '<li><svg viewBox="0 0 26 10"><line x1="0" x2="26" y1="5" y2="5" stroke="' + s.color + '" stroke-width="2"/></svg>' + esc(s.name) + "</li>"; });
    if (hasProv) key.push('<li><svg viewBox="0 0 26 10"><line x1="0" x2="26" y1="5" y2="5" stroke="var(--ink2)" stroke-width="2" stroke-dasharray="3 3"/></svg>Provisional days, may change</li>');
    if (cfg.thr != null) key.push('<li><svg viewBox="0 0 26 10"><line x1="0" x2="26" y1="5" y2="5" stroke="var(--hot)" stroke-width="1.5" stroke-dasharray="6 4"/></svg>Heatwave threshold today</li>');
    if (rails.length) key.push('<li><svg viewBox="0 0 26 10"><rect y="2" width="26" height="6" rx="3" fill="var(--ink2)"/></svg>Bars under the chart: days inside a marine heatwave</li>');
    else if (cfg.shade) key.push('<li><svg viewBox="0 0 26 10"><rect width="26" height="10" fill="var(--hot)" opacity=".25"/></svg>Marine heatwave days</li>');
    keyBox.innerHTML = key.join("");

    var allDays = {}; S.forEach(function (s) { s.days.forEach(function (d) { allDays[d] = 1; }); });
    var days = Object.keys(allDays).map(Number).sort(function (a, b) { return b - a; });
    tableBox.innerHTML = '<table><caption class="sr">' + esc(cfg.label) + '</caption><thead><tr><th>Date</th>' + S.map(function (s) { return '<th class="num">' + esc(s.name) + "</th>"; }).join("") + "</tr></thead><tbody>" +
      days.map(function (d) { return "<tr><td>" + M.fmtDate(M.isoOf(d)) + "</td>" + S.map(function (s) { var i = s.map[d]; return '<td class="num">' + (i == null || s.values[i] == null ? "n/a" : cfg.fmt(s.values[i], true)) + (i != null && s.prov[i] ? "*" : "") + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody></table>" +
      (hasProv ? '<p class="panel__hint">* provisional</p>' : "");
  };

  // ---------- heat strips (one row per region) ----------
  var revealed = false;
  M.strips = function (box, ids) {
    var pal = M.palette(), html = "", longest = null;
    ids.forEach(function (id) {
      var sl = M.slice(id), hw = M.D.hw[id]; if (!sl) return;
      var n = sl.dates.length; if (!n) { html += '<div class="strip-row"><span class="strip-row__name">' + M.name(id) + '</span><span class="na">No data in this period</span></div>'; return; }
      if (!longest || n > longest.length) longest = sl.dates;
      var svg = '<svg viewBox="0 0 ' + n + ' 44" preserveAspectRatio="none" role="img" aria-label="' + esc(M.name(id)) + ' daily anomaly, ' + n + ' days"><g' + (revealed ? "" : ' style="animation:none"') + ">";
      sl.anom.forEach(function (a, i) { svg += '<rect x="' + i + '" y="0" width="1.1" height="36" fill="' + anomColor(a, pal) + '"/>'; });
      var a0 = M.day(sl.dates[0]);
      (hw ? hw.events : []).forEach(function (e) {
        var a = Math.max(M.day(e.start) - a0, 0), b = Math.min(M.day(e.end) - a0, n - 1); if (b < 0 || a > n - 1) return;
        svg += '<rect x="' + a + '" y="39" width="' + (b - a + 1) + '" height="5" fill="var(--ink)"/>';
      });
      svg += "</g></svg>";
      html += '<div class="strip-row" data-id="' + id + '"><span class="strip-row__name">' + M.name(id) + "</span>" + svg + "</div>";
    });
    if (longest) {
      var n2 = longest.length, last = -99, ax = "";
      longest.forEach(function (d, i) { if (d.slice(8) !== "01") return; var pos = (i + .5) / n2 * 100; if (pos < 3 || pos - last < (innerWidth < 600 ? 16 : 7)) return; last = pos;
        ax += '<span style="left:' + pos + '%">' + new Date(d + "T00:00:00Z").toLocaleDateString("en-GB", { month: "short", timeZone: "UTC" }) + (d.slice(5, 7) === "01" ? " " + d.slice(2, 4) : "") + "</span>"; });
      html += '<div class="axis-months" aria-hidden="true">' + ax + "</div>";
    }
    html += '<div class="scale"><div class="scale__bar" style="background:' + M.scaleGradient() + '"></div><div class="scale__ends"><span>2 °C cooler than usual</span><span>usual</span><span>2 °C warmer</span></div></div>';
    box.innerHTML = html;
    Array.prototype.forEach.call(box.querySelectorAll(".strip-row[data-id]"), function (row) {
      var id = row.dataset.id, sl = M.slice(id), svg = row.querySelector("svg"); if (!svg) return;
      svg.addEventListener("pointermove", function (ev) {
        var r = svg.getBoundingClientRect(), i = Math.max(0, Math.min(sl.dates.length - 1, Math.floor((ev.clientX - r.left) / r.width * sl.dates.length)));
        M.tip(ev.clientX, ev.clientY, "<b>" + M.fmtDate(sl.dates[i]) + "</b>" + M.name(id) + "<br>" + M.sign(sl.anom[i], 2) + " °C vs usual" + (sl.prov[i] ? "<br>Provisional" : ""));
      });
      svg.addEventListener("pointerleave", M.untip);
    });
    revealed = true;
  };

  // ---------- timeline of past heatwaves ----------
  M.timeline = function (box, ids, startIso, endIso) {
    var W = Math.max(320, box.clientWidth || 800), rowH = 34, m = { l: W < 560 ? 0 : 118, r: 10, t: 6, b: 26 }, top = W < 560 ? 18 : 0;
    var H = m.t + ids.length * (rowH + top) + m.b, d0 = M.day(startIso), d1 = M.day(endIso), iw = W - m.l - m.r;
    var X = function (d) { return m.l + (d - d0) / Math.max(1, d1 - d0) * iw; };
    var g = ['<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Timeline of marine heatwaves, one row per region. A table follows.">'];
    var y0 = new Date(startIso).getUTCFullYear(), y1 = new Date(endIso).getUTCFullYear(), span = y1 - y0, stepY = span > 20 ? 5 : span > 8 ? 2 : 1;
    for (var y = Math.ceil(y0 / stepY) * stepY; y <= y1; y += stepY) { var x = X(M.day(y + "-01-01")); if (x < m.l) continue; g.push('<line class="grid-line" x1="' + x + '" x2="' + x + '" y1="' + m.t + '" y2="' + (H - m.b) + '"/><text x="' + x + '" y="' + (H - 8) + '" text-anchor="middle">' + y + "</text>"); }
    ids.forEach(function (id, r) {
      var y = m.t + r * (rowH + top) + top;
      g.push('<text x="0" y="' + (W < 560 ? y - 5 : y + rowH / 2 + 4) + '" style="font-weight:700;fill:var(--ink)">' + esc(M.name(id)) + "</text>");
      g.push('<rect x="' + m.l + '" y="' + y + '" width="' + iw + '" height="' + rowH + '" rx="6" fill="var(--mid)" opacity=".55"/>');
      ((M.D.hw[id] || {}).events || []).forEach(function (e) {
        var a = M.day(e.start), b = M.day(e.end); if (b < d0 || a > d1) return;
        g.push('<rect class="ev" data-id="' + id + '" data-e="' + esc(e.id || e.start) + '" x="' + X(Math.max(a, d0)).toFixed(1) + '" y="' + (y + 3) + '" width="' + Math.max(2, X(Math.min(b, d1) + 1) - X(Math.max(a, d0))).toFixed(1) + '" height="' + (rowH - 6) + '" rx="2" fill="var(--cat' + (e.category || 1) + ')"/>');
      });
    });
    g.push("</svg>"); box.innerHTML = g.join("");
    box.querySelectorAll(".ev").forEach(function (el) {
      el.addEventListener("pointermove", function (ev) {
        var id = el.dataset.id, e = M.D.hw[id].events.filter(function (x) { return String(x.id || x.start) === el.dataset.e; })[0]; if (!e) return;
        M.tip(ev.clientX, ev.clientY, "<b>" + M.name(id) + "</b>" + M.fmtDate(e.start, "short") + " to " + M.fmtDate(e.end) + "<br>" + e.duration_days + " days, " + esc(e.category_name || "") + "<br>Peak " + M.sign(e.peak_anom, 2) + " °C");
      });
      el.addEventListener("pointerleave", M.untip);
    });
  };

  // ---------- heatwaves started per year ----------
  M.yearLines = function (box, keyBox, ids, y0, y1) {
    var W = Math.max(320, box.clientWidth || 700), H = 230, m = { l: 34, r: W > 560 ? 96 : 14, t: 12, b: 26 }, iw = W - m.l - m.r, ih = H - m.t - m.b;
    var counts = {}, max = 1;
    ids.forEach(function (id) { counts[id] = {}; ((M.D.hw[id] || {}).events || []).forEach(function (e) { var y = +e.start.slice(0, 4); counts[id][y] = (counts[id][y] || 0) + 1; }); for (var y = y0; y <= y1; y++) max = Math.max(max, counts[id][y] || 0); });
    var top = Math.ceil(max / 2) * 2 || 2, X = function (y) { return m.l + (y1 === y0 ? iw / 2 : (y - y0) / (y1 - y0) * iw); }, Y = function (v) { return m.t + (1 - v / top) * ih; };
    var g = ['<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Heatwaves started per year, by region">'];
    for (var v = 0; v <= top; v += top > 6 ? 2 : 1) g.push('<line class="grid-line" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + Y(v) + '" y2="' + Y(v) + '"/><text x="' + (m.l - 6) + '" y="' + (Y(v) + 4) + '" text-anchor="end">' + v + "</text>");
    var stepY = y1 - y0 > 20 ? 5 : y1 - y0 > 8 ? 2 : 1;
    for (var y = Math.ceil(y0 / stepY) * stepY; y <= y1; y += stepY) g.push('<text x="' + X(y) + '" y="' + (H - 8) + '" text-anchor="middle">' + y + "</text>");
    var ends = [];
    ids.forEach(function (id) {
      var d = ""; for (var y = y0; y <= y1; y++) d += (y === y0 ? "M" : "L") + X(y).toFixed(1) + " " + Y(counts[id][y] || 0).toFixed(1);
      g.push('<path class="line" stroke="' + M.color(id) + '" d="' + d + '"/>'); ends.push({ id: id, y: Y(counts[id][y1] || 0) });
    });
    if (ids.length > 1 && m.r > 50) { ends.sort(function (a, b) { return a.y - b.y; }); for (var i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 14) ends[i].y = ends[i - 1].y + 14; ends.forEach(function (e) { g.push('<text class="end-label" x="' + (W - m.r + 8) + '" y="' + (e.y + 4) + '" fill="var(--ink)">' + esc(M.name(e.id)) + "</text>"); }); }
    g.push('<line class="xhair" id="yx" y1="' + m.t + '" y2="' + (m.t + ih) + '" style="display:none"/></svg>'); box.innerHTML = g.join("");
    var svg = box.querySelector("svg"), yx = svg.querySelector("#yx");
    svg.addEventListener("pointermove", function (ev) {
      var r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) / r.width * W, y = Math.max(y0, Math.min(y1, Math.round(y0 + (px - m.l) / iw * (y1 - y0))));
      yx.style.display = ""; yx.setAttribute("x1", X(y)); yx.setAttribute("x2", X(y));
      M.tip(ev.clientX, ev.clientY, "<b>" + y + "</b>" + ids.map(function (id) { return '<span class="sw" style="background:' + M.color(id) + '"></span>' + esc(M.name(id)) + " " + (counts[id][y] || 0); }).join("<br>"));
    });
    svg.addEventListener("pointerleave", function () { yx.style.display = "none"; M.untip(); });
    keyBox.innerHTML = ids.map(function (id) { return '<li><svg viewBox="0 0 26 10"><line x1="0" x2="26" y1="5" y2="5" stroke="' + M.color(id) + '" stroke-width="2"/></svg>' + esc(M.name(id)) + "</li>"; }).join("");
  };
})();
