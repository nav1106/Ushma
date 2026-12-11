/* core.js: data, shared filters, router, the "sky", tooltip. Pages are in pages.js, drawing in charts.js. */
(function () {
  "use strict";
  var M = (window.MHW = { pages: {} });
  var CFG = window.MHW_CONFIG || {};
  M.SAME = CFG.apiBase === ".";
  M.API = M.SAME ? "" : String(CFG.apiBase || "").replace(/\/+$/, "");

  M.REGIONS = [
    { id: "arabian_sea", name: "Arabian Sea" },
    { id: "bay_of_bengal", name: "Bay of Bengal" },
    { id: "indian_coast", name: "Indian Coast" }
  ];
  M.HORIZONS = [1, 2, 4];
  M.WHEN = { 1: "Next week", 2: "In 2 weeks", 4: "In 4 weeks" };
  M.WHEN_SHORT = { 1: "next week", 2: "in 2 weeks", 4: "in 4 weeks" };
  M.WHEN_PILL = { 1: "1 wk", 2: "2 wk", 4: "4 wk" };
  M.CATS = ["", "Moderate", "Strong", "Severe", "Extreme"];

  // ---------- small helpers ----------
  M.$ = function (id) { return document.getElementById(id); };
  M.esc = function (t) { return String(t == null ? "" : t).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); };
  M.name = function (id) { var r = M.REGIONS.filter(function (x) { return x.id === id; })[0]; return r ? r.name : id; };
  M.color = function (id) { return "var(--r-" + id + ")"; };
  // How many days old a YYYY-MM-DD date is. NOAA normally trails by about 3 days, so more than 4 means it is late.
  M.ageDays = function (iso) {
    var t = Date.now(), d = Date.parse(iso + "T00:00:00Z");
    return isNaN(d) ? 0 : Math.floor((t - d) / 86400000);
  };
  M.isLate = function (iso) { return M.ageDays(iso) > 4; };

  M.fmtDate = function (iso, mode) {
    if (!iso) return "";
    var d = new Date(String(iso).slice(0, 10) + "T00:00:00Z");
    var o = mode === "short" ? { day: "numeric", month: "short", timeZone: "UTC" } : mode === "month" ? { month: "short", year: "numeric", timeZone: "UTC" } : { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" };
    return d.toLocaleDateString("en-GB", o);
  };
  M.sign = function (x, d) { return x == null || isNaN(x) ? "n/a" : (x > 0.0001 ? "+" : x < -0.0001 ? "−" : "") + Math.abs(x).toFixed(d == null ? 1 : d); };
  M.n2 = function (x) { return x == null ? "n/a" : Number(x).toFixed(2); };
  M.day = function (iso) { return Math.round(Date.parse(String(iso).slice(0, 10) + "T00:00:00Z") / 864e5); };
  M.isoOf = function (dayNumber) { return new Date(dayNumber * 864e5).toISOString().slice(0, 10); };
  M.reduced = function () { return window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches; };

  // ---------- shared filters (kept for the visit, so they follow you from page to page) ----------
  var DEFAULTS = { regions: ["arabian_sea", "bay_of_bengal", "indian_coast"], days: 365, from: "", to: "", horizons: [1, 2, 4], window: "hold_out", years: 10, metric: "anom", onlyAlerts: false };
  M.F = JSON.parse(JSON.stringify(DEFAULTS));
  try { var saved = JSON.parse(sessionStorage.getItem("ushma-filters") || "null"); if (saved) Object.keys(DEFAULTS).forEach(function (k) { if (saved[k] != null) M.F[k] = saved[k]; }); } catch (e) {}
  function persist() { try { sessionStorage.setItem("ushma-filters", JSON.stringify(M.F)); } catch (e) {} }
  M.set = function (patch) { Object.keys(patch).forEach(function (k) { M.F[k] = patch[k]; }); persist(); M.update(); };
  M.toggle = function (key, value) {
    var cur = M.F[key].slice(), i = cur.indexOf(value);
    if (i >= 0) { if (cur.length === 1) return; cur.splice(i, 1); } else cur.push(value);
    var order = key === "regions" ? M.REGIONS.map(function (r) { return r.id; }) : M.HORIZONS;
    cur.sort(function (a, b) { return order.indexOf(a) - order.indexOf(b); });
    var p = {}; p[key] = cur; M.set(p);
  };
  M.selected = function () { return M.F.regions.filter(function (id) { return M.D.series[id]; }); };

  // ---------- data ----------
  M.D = { loaded: false, series: {}, hw: {}, scores: {}, metrics: null, alerts: null, errors: {}, fatal: null };

  function getJson(path) {
    var ctl = new AbortController(), timer = setTimeout(function () { ctl.abort(); }, 60000);
    return fetch(M.API + path, { signal: ctl.signal }).then(function (r) {
      clearTimeout(timer);
      if (!r.ok) return r.json().catch(function () { return {}; }).then(function (b) { throw new Error(b.detail || "The data service answered with status " + r.status + "."); });
      return r.json();
    }, function (e) {
      clearTimeout(timer);
      throw new Error(e.name === "AbortError" ? "The data service took too long to answer." : "Could not reach the data service at " + (M.API || "this site") + ".");
    });
  }

  M.load = function () {
    return getJson("/bootstrap?days=730").then(function (b) {
      var D = M.D;
      D.errors = b.errors || {};
      var hist = (b.history && b.history.regions) || {};
      Object.keys(hist).forEach(function (id) {
        var h = hist[id], idx = {};
        h.dates.forEach(function (d, i) { idx[d] = i; });
        D.series[id] = { dates: h.dates, sst: h.sst, anom: h.anom, prov: h.provisional, idx: idx };
      });
      Object.keys(b.heatwaves || {}).forEach(function (id) { if (b.heatwaves[id]) D.hw[id] = b.heatwaves[id]; });
      var models = (b.models && b.models.regions) || {};
      Object.keys(models).forEach(function (id) { D.scores[id] = {}; models[id].forEach(function (s) { D.scores[id][s.horizon_weeks] = s; }); });
      D.metrics = b.metrics; D.alerts = b.alerts; D.loaded = true;
      if (!Object.keys(D.series).length && !Object.keys(D.hw).length) D.fatal = Object.keys(D.errors).map(function (k) { return D.errors[k]; })[0] || "No data has been published yet.";
    }, function (e) { M.D.fatal = e.message; M.D.loaded = true; });
  };

  // ---------- what the sea is doing now ----------
  M.stateOf = function (id) {
    var s = M.D.series[id], hw = M.D.hw[id], cur = hw && hw.current;
    var last = s ? s.dates.length - 1 : -1;
    var anom = cur && cur.anom != null ? cur.anom : last >= 0 ? s.anom[last] : null;
    var sst = cur && cur.sst != null ? cur.sst : last >= 0 ? s.sst[last] : null;
    var ongoing = hw && hw.events.filter(function (e) { return e.ongoing; })[0];
    var inHw = !!(cur && cur.in_heatwave);
    var kind = inHw ? "heatwave" : anom == null ? "usual" : anom >= 0.5 ? "warm" : anom <= -0.5 ? "cool" : "usual";
    return { id: id, name: M.name(id), ok: last >= 0 || !!cur, inHw: inHw, days: cur && cur.days_above_threshold, anom: anom, sst: sst, kind: kind,
      cat: ongoing && ongoing.category_name, date: cur && cur.date || (last >= 0 ? s.dates[last] : null), threshold: cur && cur.threshold };
  };
  M.stateWords = function (st) {
    if (!st.ok) return "No data yet";
    if (st.inHw) return "In a marine heatwave" + (st.days ? ", day " + st.days : "") + (st.cat ? ", " + st.cat.toLowerCase() : "");
    return st.kind === "warm" ? "Warmer than usual, not a heatwave" : st.kind === "cool" ? "Cooler than usual" : "About the usual temperature";
  };
  M.worst = function (ids) {
    var order = ["heatwave", "warm", "cool", "usual"], kinds = ids.map(function (id) { return M.stateOf(id).kind; });
    for (var i = 0; i < order.length; i++) if (kinds.indexOf(order[i]) >= 0) return order[i];
    return "usual";
  };
  M.alertsNow = function () {   // [{id, horizons:[...]}]
    var out = [];
    M.REGIONS.forEach(function (r) {
      var hs = M.HORIZONS.filter(function (h) { var s = (M.D.scores[r.id] || {})[h]; return s && s.onset_alert; });
      if (hs.length) out.push({ id: r.id, horizons: hs });
    });
    return out;
  };

  // the series of one region cut to the chosen period (index range + arrays)
  M.slice = function (id) {
    var s = M.D.series[id]; if (!s) return null;
    var n = s.dates.length, i0 = 0, i1 = n - 1;
    if (M.F.days === "custom" && M.F.from) {
      i0 = s.dates.findIndex(function (d) { return d >= M.F.from; }); if (i0 < 0) i0 = n;
      var j = M.F.to ? s.dates.map(function (d) { return d <= M.F.to; }).lastIndexOf(true) : n - 1; i1 = j;
    } else i0 = Math.max(0, n - Number(M.F.days || 365));
    if (i1 < i0) return { dates: [], sst: [], anom: [], prov: [], i0: i0 };
    return { dates: s.dates.slice(i0, i1 + 1), sst: s.sst.slice(i0, i1 + 1), anom: s.anom.slice(i0, i1 + 1), prov: s.prov.slice(i0, i1 + 1), i0: i0 };
  };
  M.rangeSummary = function (id) {
    var sl = M.slice(id), hw = M.D.hw[id]; if (!sl || !sl.dates.length) return null;
    var vals = sl.anom.filter(function (v) { return v != null; });
    var peak = -Infinity, peakAt = null; sl.anom.forEach(function (v, i) { if (v != null && v > peak) { peak = v; peakAt = sl.dates[i]; } });
    var a = sl.dates[0], b = sl.dates[sl.dates.length - 1], hwDays = 0, starts = 0;
    (hw ? hw.events : []).forEach(function (e) {
      var lo = e.start > a ? e.start : a, hi = e.end < b ? e.end : b;
      if (hi >= lo) hwDays += M.day(hi) - M.day(lo) + 1;
      if (e.start >= a && e.start <= b) starts++;
    });
    return { days: sl.dates.length, avg: vals.length ? vals.reduce(function (x, y) { return x + y; }, 0) / vals.length : null,
      peak: isFinite(peak) ? peak : null, peakAt: peakAt, hwDays: hwDays, starts: starts, from: a, to: b };
  };

  // ---------- tooltip ----------
  M.tip = function (x, y, html) {
    var t = M.$("tip"); t.innerHTML = html; t.hidden = false;
    var w = t.offsetWidth, h = t.offsetHeight, left = x + 14; if (left + w > innerWidth - 8) left = x - w - 14;
    var top = y - h - 12; if (top < 8) top = y + 18;
    t.style.left = Math.max(8, left) + "px"; t.style.top = top + "px";
  };
  M.untip = function () { M.$("tip").hidden = true; };

  // ---------- the scene ----------
  var skyBase = "usual";
  M.sky = function (state) { skyBase = state; M.$("sky").setAttribute("data-state", state); };
  M.skyPreview = function (state) { M.$("sky").setAttribute("data-state", state || skyBase); };
  M.horizon = function (activeId) {
    var svg = M.$("horizon"); if (!svg) return;
    if (!svg.dataset.built) {
      var html = '<rect class="base" x="0" y="79" width="1000" height="2"/>';
      M.REGIONS.forEach(function (r) {
        var s = M.D.series[r.id]; if (!s) return;
        var a = s.anom.slice(-365), n = a.length, pts = [];
        for (var i = 0; i < n; i++) {
          var lo = Math.max(0, i - 9), hi = Math.min(n - 1, i + 9), sum = 0, c = 0;
          for (var k = lo; k <= hi; k++) if (a[k] != null) { sum += a[k]; c++; }
          var v = c ? sum / c : 0; v = Math.max(-2, Math.min(2, v));
          pts.push((i / (n - 1) * 1000).toFixed(1) + "," + (78 - (v + 2) / 4 * 56).toFixed(1));
        }
        html += '<path data-region="' + r.id + '" d="M0,80 L' + pts.join(" L") + ' L1000,80 Z"/>';
      });
      svg.innerHTML = html; svg.dataset.built = "1";
    }
    Array.prototype.forEach.call(svg.querySelectorAll("path"), function (p) { p.classList.toggle("is-on", p.dataset.region === activeId); });
  };

  // ---------- filters (they live in the sidebar) ----------
  var CONTROLS = {
    regions: function () {
      return '<div class="fgroup" role="group" aria-label="Regions"><span class="fgroup__label">Regions</span>' + M.REGIONS.map(function (r) {
        var st = M.stateOf(r.id);
        return '<button type="button" class="rrow" data-k="regions" data-v="' + r.id + '" aria-pressed="false" style="--c:' + M.color(r.id) + '"><i></i>' + r.name + "<em>" + (st.anom != null ? M.sign(st.anom) + "°" : "") + "</em></button>";
      }).join("") + "</div>";
    },
    days: function () {
      var opts = [[30, "1 month"], [90, "3 months"], [180, "6 months"], [365, "1 year"], [730, "2 years"], ["custom", "Pick dates"]];
      return '<div class="fgroup" role="group" aria-label="Period"><span class="fgroup__label">Period</span><div class="seg">' + opts.map(function (o) {
        return '<button type="button" data-k="days" data-v="' + o[0] + '" aria-pressed="false">' + o[1] + "</button>";
      }).join("") + '</div><div class="dates" id="dates" hidden><label>From <input type="date" id="d-from"></label><label>To <input type="date" id="d-to"></label></div></div>';
    },
    horizons: function () {
      return '<div class="fgroup" role="group" aria-label="Look-ahead"><span class="fgroup__label">Look-ahead</span><div class="fgroup__row">' + M.HORIZONS.map(function (h) {
        return '<button type="button" class="chip" data-k="horizons" data-v="' + h + '" aria-pressed="false">' + M.WHEN[h] + "</button>";
      }).join("") + "</div></div>";
    },
    window: function () {
      return '<div class="fgroup" role="group" aria-label="Tested on"><span class="fgroup__label">Tested on</span><div class="seg"><button type="button" data-k="window" data-v="hold_out" aria-pressed="false">Last 12 months</button><button type="button" data-k="window" data-v="all_window" aria-pressed="false">Last 4 years</button></div></div>';
    },
    years: function () {
      return '<div class="fgroup" role="group" aria-label="Years"><span class="fgroup__label">Years</span><div class="seg">' + [[5, "Last 5"], [10, "Last 10"], [0, "Since 1991"]].map(function (o) {
        return '<button type="button" data-k="years" data-v="' + o[0] + '" aria-pressed="false">' + o[1] + "</button>";
      }).join("") + "</div></div>";
    }
  };
  var multi = { regions: 1, horizons: 1 };

  M.buildFilters = function (controls) {
    var bar = M.$("filters");
    if (!controls || !controls.length) { bar.hidden = true; bar.innerHTML = ""; return; }
    bar.hidden = false;
    bar.innerHTML = controls.map(function (c) { return CONTROLS[c](); }).join("");
    bar.onclick = function (ev) {
      var b = ev.target.closest("button[data-k]"); if (!b) return;
      var k = b.dataset.k, v = b.dataset.v;
      if (multi[k]) return M.toggle(k, k === "horizons" ? Number(v) : v);
      if (k === "days") {
        if (v === "custom") { var s = M.D.series[M.selected()[0]]; var p = { days: "custom" }; if (!M.F.from && s) { p.from = s.dates[Math.max(0, s.dates.length - 90)]; p.to = s.dates[s.dates.length - 1]; } return M.set(p); }
        return M.set({ days: Number(v) });
      }
      if (k === "years") return M.set({ years: Number(v) });
      var p2 = {}; p2[k] = v; M.set(p2);
    };
    // pointing at a region shows its sea in the scene
    Array.prototype.forEach.call(bar.querySelectorAll(".rrow"), function (b) {
      var on = function () { if (M.D.loaded && !M.D.fatal) M.skyPreview(M.stateOf(b.dataset.v).kind); };
      b.addEventListener("pointerenter", on); b.addEventListener("focus", on);
      b.addEventListener("pointerleave", function () { M.skyPreview(null); }); b.addEventListener("blur", function () { M.skyPreview(null); });
    });
    var df = M.$("d-from"), dt = M.$("d-to");
    if (df) {
      var s0 = M.D.series[M.selected()[0] || M.REGIONS[0].id];
      if (s0) { df.min = dt.min = s0.dates[0]; df.max = dt.max = s0.dates[s0.dates.length - 1]; }
      var chg = function () { if (df.value && dt.value && df.value <= dt.value) M.set({ days: "custom", from: df.value, to: dt.value }); };
      df.onchange = dt.onchange = chg;
    }
    M.syncFilters();
  };
  M.syncFilters = function () {
    Array.prototype.forEach.call(M.$("filters").querySelectorAll("button[data-k]"), function (b) {
      var k = b.dataset.k, v = b.dataset.v, on;
      if (multi[k]) on = M.F[k].map(String).indexOf(v) >= 0; else on = String(M.F[k]) === v;
      b.setAttribute("aria-pressed", String(on));
    });
    var dates = M.$("dates"); if (dates) { dates.hidden = M.F.days !== "custom"; M.$("d-from").value = M.F.from || ""; M.$("d-to").value = M.F.to || ""; }
  };
  M.filterSummary = function (controls) {
    var bits = [];
    if (controls.indexOf("regions") >= 0) bits.push(M.F.regions.length === M.REGIONS.length ? "All regions" : M.F.regions.map(M.name).join(", "));
    if (controls.indexOf("days") >= 0) bits.push(M.F.days === "custom" ? "Custom dates" : ({ 30: "1 month", 90: "3 months", 180: "6 months", 365: "1 year", 730: "2 years" }[M.F.days] || M.F.days + " days"));
    if (controls.indexOf("horizons") >= 0) bits.push(M.F.horizons.length === 3 ? "All look-aheads" : M.F.horizons.map(function (h) { return M.WHEN_SHORT[h]; }).join(", "));
    if (controls.indexOf("window") >= 0) bits.push(M.F.window === "hold_out" ? "Last 12 months" : "Last 4 years");
    if (controls.indexOf("years") >= 0) bits.push(M.F.years ? "Last " + M.F.years + " years" : "Since 1991");
    return bits.join(" · ");
  };

  // ---------- drawer (small screens) ----------
  function drawer(open) {
    var side = M.$("side"); side.classList.toggle("is-open", open);
    M.$("scrim").hidden = !open; M.$("menu").setAttribute("aria-expanded", String(open));
    document.body.style.overflow = open ? "hidden" : "";
  }
  M.drawer = drawer;

  // ---------- router ----------
  var current = null;
  function pathNow() { return (location.hash.replace(/^#/, "") || "/").split("?")[0]; }

  function headHTML(page) {
    var ctx = page.controls && page.controls.length ? '<button type="button" class="head__ctx" id="ctx" aria-label="Change what is shown">' + M.esc(M.filterSummary(page.controls)) + " · Change</button>" : "";
    return '<h1 id="page-title">' + page.heading + "</h1><p>" + page.lede + "</p>" + ctx;
  }

  function markNav() {
    var nav = M.$("nav"), mark = M.$("navmark"), a = nav.querySelector('a[aria-current="page"]');
    if (!a) { mark.style.opacity = 0; return; }
    mark.style.height = a.offsetHeight + "px"; mark.style.transform = "translateY(" + a.offsetTop + "px)"; mark.style.opacity = 1;
  }

  function paint(page, fresh) {
    var D = M.D, view = M.$("view"), head = M.$("head"), home = page.path === "/";
    head.hidden = home;
    if (!D.loaded) { if (!home) head.innerHTML = headHTML(page); view.innerHTML = '<div class="loading"><i></i><p>Reading the sea. The first load can take a few seconds while the service wakes up.</p></div>'; return; }
    if (D.fatal) {
      if (!home) head.innerHTML = headHTML(page);
      view.innerHTML = '<div class="msg" style="margin:5rem auto;max-width:34rem"><b>Ushma could not load its data.</b>' + M.esc(D.fatal) + (M.SAME ? "" : " Check that apiBase in config.js is your API address.") + "</div>";
      return;
    }
    if (fresh && !home) head.innerHTML = headHTML(page);
    var ctx = M.$("ctx"); if (ctx) ctx.onclick = function () { drawer(true); };
    view.innerHTML = "";
    page.body(view);
    if (page.after) page.after();
    var sel = M.selected();
    M.sky(page.ambient ? page.ambient() : M.worst(sel.length ? sel : M.REGIONS.map(function (r) { return r.id; })));
    var last = ""; M.REGIONS.forEach(function (r) { var s = D.series[r.id]; if (s && s.dates[s.dates.length - 1] > last) last = s.dates[s.dates.length - 1]; });
    M.$("stamp").textContent = !last ? "" : M.isLate(last)
      ? "Sea data to " + M.fmtDate(last) + ". NOAA has not published newer data yet (" + M.ageDays(last) + " days ago). This page updates by itself when it does."
      : "Sea data to " + M.fmtDate(last) + ". The newest days are provisional.";
    var n = M.alertsNow().length, c = M.$("alert-count"); c.hidden = !n; c.textContent = n; c.setAttribute("aria-label", n + " active alerts");
  }

  M.update = function () {   // a filter changed: redraw the body, keep the sidebar and scroll position
    if (!current) return;
    M.syncFilters();
    var ctx = M.$("ctx"); if (ctx && current.controls) ctx.textContent = M.filterSummary(current.controls) + " · Change";
    paint(current, false);
  };

  function navigate(first) {
    var path = pathNow(), page = M.pages[path] || M.pages["/"];
    var changed = !current || current.path !== page.path;
    var view = M.$("view");
    var run = function () {
      current = page;
      document.title = (page.path === "/" ? "Ushma: marine heatwave watch" : page.title + " | Ushma");
      document.body.classList.toggle("is-home", page.path === "/");
      Array.prototype.forEach.call(M.$("nav").querySelectorAll("a"), function (a) { if (a.dataset.route === page.path) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
      M.buildFilters(page.controls);
      drawer(false);
      paint(page, true);
      markNav();
      view.classList.remove("is-leaving");
      if (!first) { window.scrollTo(0, 0); if (page.path !== "/") M.$("head").focus({ preventScroll: true }); }
    };
    if (first || !changed || M.reduced()) run(); else { view.classList.add("is-leaving"); setTimeout(run, 190); }
  }

  // ---------- start ----------
  M.start = function () {
    M.$("menu").addEventListener("click", function () { drawer(!M.$("side").classList.contains("is-open")); });
    M.$("scrim").addEventListener("click", function () { drawer(false); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") drawer(false); });
    window.addEventListener("hashchange", function () { navigate(false); });
    window.addEventListener("resize", (function () { var tm = 0, w = innerWidth; return function () { clearTimeout(tm); tm = setTimeout(function () { markNav(); if (innerWidth !== w) { w = innerWidth; if (M.D.loaded && !M.D.fatal) M.update(); } }, 150); }; })());
    if (!M.API && !M.SAME) { M.D.loaded = true; M.D.fatal = "The API address is not set. Open config.js and set apiBase to your mhw-api Function URL."; }
    navigate(true);
    if (!M.D.loaded) M.load().then(function () { navigate(true); });
  };
})();
