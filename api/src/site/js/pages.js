/* pages.js: the seven pages. Each has a heading, a lede, the filters it uses (shown in the sidebar), and a body. */
(function () {
  "use strict";
  var M = window.MHW, esc = M.esc;

  function page(p) { M.pages[p.path] = p; }
  var ARROW = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
  function catChip(e) { return '<span class="chipdot" style="--c:var(--cat' + (e.category || 1) + ')"><i></i>' + esc(e.category_name || "") + "</span>"; }
  function dot(id) { return '<span class="chipdot" style="--c:' + M.color(id) + '"><i></i>' + M.name(id) + "</span>"; }
  function evidence(ho) {
    if (!ho || ho.heatwave_starts == null && ho.onsets == null) return "No track record yet";
    var n = ho.heatwave_starts != null ? ho.heatwave_starts : ho.onsets;
    if (n < 5) return "Too few events to judge";
    var auc = ho.onset_roc_auc; if (auc == null) return "Track record unclear";
    return auc >= 0.75 ? "Useful so far" : auc >= 0.6 ? "Weak" : "Near a coin toss";
  }
  function mdash(v, d) { return v == null ? '<span class="na" title="Not defined for this window">n/a</span>' : v.toFixed(d == null ? 2 : d); }
  function istTime(iso) { return new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }) + " IST"; }
  function allIds() { return M.REGIONS.map(function (r) { return r.id; }); }

  // =====================================================================================
  // Overview: the front door
  // =====================================================================================
  function bestAuc() {
    var m = M.D.metrics, best = null, cnt = 0; if (!m) return { best: null, cnt: 0 };
    Object.keys(m.regions).forEach(function (id) { m.regions[id].forEach(function (r) { var w = r.hold_out; if (w) { cnt++; if (w.onset_roc_auc != null && (!best || w.onset_roc_auc > best.v)) best = { v: w.onset_roc_auc, id: id, h: r.horizon_weeks }; } }); });
    return { best: best, cnt: cnt };
  }
  function perYear(n) {
    var counts = {}, endY = 0;
    M.REGIONS.forEach(function (r) { var s = M.D.series[r.id]; if (s) endY = Math.max(endY, +s.dates[s.dates.length - 1].slice(0, 4)); ((M.D.hw[r.id] || {}).events || []).forEach(function (e) { var y = +e.start.slice(0, 4); counts[y] = (counts[y] || 0) + 1; }); });
    var out = []; for (var y = endY - n + 1; y <= endY; y++) out.push(counts[y] || 0); return out;
  }

  // ---------- extras: briefing (Bedrock), sign-up (SNS), SQL explorer (Athena) ----------
  function post(path, body) {
    return fetch(M.API + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(j.detail || ("Something went wrong (" + r.status + ")")); return j; }); });
  }
  function getJSON(path) {
    return fetch(M.API + path).then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(j.detail || ("Error " + r.status)); return j; }); });
  }
  function modelLabel(id) {
    if (!id) return "an AI model";
    var m = /^amazon\.([a-z0-9-]+?)(-v\d.*)?$/.exec(id);
    return m ? "Amazon " + m[1].split("-").map(function (w) { return w.charAt(0).toUpperCase() + w.slice(1); }).join(" ") : id;
  }
  function bytes(n) { return n == null ? "" : n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB"; }

  var briefing = null, briefingFailed = false;
  function paintBriefing() {
    var b = briefing, body = M.$("brief-body"); if (!body) return;
    body.innerHTML = esc(b.text).split(/\n+/).map(function (t) { return "<p>" + t + "</p>"; }).join("");
    M.$("brief-src").textContent = (b.source === "bedrock" ? "Written by " + modelLabel(b.model) + " on Amazon Bedrock" : "Plain summary, no AI model used") + ", " + istTime(b.generated_at);
    var facts = Object.keys((b.facts || {}).regions || {}).map(function (id) {
      var r = b.facts.regions[id], n = r.now;
      var w = !n ? "no current data" : (n.state === "heatwave" ? "in a heatwave" : n.state === "building" ? "warm, not yet a heatwave" : "normal") + (n.above_normal_c == null ? "" : ", " + M.sign(n.above_normal_c) + " °C vs usual");
      var o = (r.outlook || []).map(function (x) { return x.when + ": score " + x.risk_score.toFixed(2) + (x.early_warning ? " (warning)" : ""); }).join("; ");
      return "<li><b>" + esc(r.name) + "</b> " + esc(w) + (o ? ". " + esc(o) + "." : "") + "</li>";
    }).join("");
    var foot = M.$("brief-foot");
    foot.innerHTML = (b.note ? '<p class="brief__note">' + esc(b.note) + "</p>" : "") + (facts ? '<details><summary>The facts it was given</summary><ul>' + facts + "</ul><p>Nothing else goes into the briefing. It is a summary of these numbers, not a forecast of its own.</p></details>" : "");
  }
  function loadBriefing() {
    var box = M.$("brief"); if (!box) return;
    if (briefingFailed) { box.hidden = true; return; }
    if (briefing) { paintBriefing(); return; }
    getJSON("/briefing").then(function (j) { briefing = j; paintBriefing(); })
      .catch(function () { briefingFailed = true; var b = M.$("brief"); if (b) b.hidden = true; });
  }

  function bindSignup() {
    var f = M.$("signup"); if (!f) return;
    var msg = M.$("su-msg"), btn = f.querySelector("button");
    getJSON("/subscribe/stats").then(function (s) {
      var c = M.$("su-count"); if (c && s.enabled && s.confirmed > 0) c.textContent = s.confirmed + (s.confirmed === 1 ? " person is" : " people are") + " subscribed.";
    }).catch(function () {});
    f.onsubmit = function (ev) {
      ev.preventDefault();
      var email = M.$("su-email").value.trim();
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { msg.className = "signup__msg is-bad"; msg.textContent = "Enter a full email address, like name@example.com."; return; }
      btn.disabled = true; msg.className = "signup__msg"; msg.textContent = "Sending the confirmation email...";
      post("/subscribe", { email: email, website: f.elements.website.value }).then(function (j) {
        msg.className = "signup__msg is-ok"; msg.textContent = j.message; M.$("su-email").value = "";
      }).catch(function (e) { msg.className = "signup__msg is-bad"; msg.textContent = e.message; })
        .then(function () { btn.disabled = false; });
    };
  }

  var exploreCache = {}, exploreCurrent = null;
  var REGION_NAMES = { arabian_sea: "Arabian Sea", bay_of_bengal: "Bay of Bengal", indian_coast: "Indian Coast" };
  function colLabel(c) {
    var unit = /_c$/.test(c) ? " (°C)" : "";
    var t = c.replace(/_c$/, "").replace(/_/g, " ");
    return t.charAt(0).toUpperCase() + t.slice(1) + unit;
  }
  function cellText(col, v) { return v == null ? null : (col === "region" ? (REGION_NAMES[v] || v) : v); }

  function bindExplore() {
    var grid = M.$("qgrid"), out = M.$("qout");
    if (!grid) return;
    function show(preset, j) {
      exploreCurrent = preset.id;
      Array.prototype.forEach.call(grid.querySelectorAll("button"), function (b) { b.setAttribute("aria-pressed", b.dataset.id === preset.id ? "true" : "false"); });
      var head = "<tr>" + j.columns.map(function (c) { return "<th>" + esc(colLabel(c)) + "</th>"; }).join("") + "</tr>";
      var rows = j.rows.map(function (r) { return "<tr>" + r.map(function (v, i) { var t = cellText(j.columns[i], v); return "<td>" + (t == null ? '<span class="na">none</span>' : esc(t)) + "</td>"; }).join("") + "</tr>"; }).join("");
      out.innerHTML = '<h3>' + esc(preset.title) + '</h3><p class="panel__hint">' + esc(preset.about) + "</p>" +
        (j.rows.length ? '<div class="table-scroll table-scroll--tall"><table><thead>' + head + "</thead><tbody>" + rows + "</tbody></table></div>" : '<p class="na">No rows came back.</p>') +
        '<p class="qstat">Answered live by Amazon Athena from the daily record, in ' + (j.engine_ms == null ? "a moment" : (j.engine_ms / 1000).toFixed(1) + " s") + ", reading " + bytes(j.scanned_bytes) + ".</p>" +
        '<details class="qsql"><summary>Show the query behind this answer</summary><pre>' + esc(j.sql) + "</pre></details>";
    }
    function ask(preset) {
      if (exploreCache[preset.id]) { show(preset, exploreCache[preset.id]); return; }
      Array.prototype.forEach.call(grid.querySelectorAll("button"), function (b) { b.disabled = true; });
      out.innerHTML = '<p class="qstat">Asking Amazon Athena...</p>';
      post("/sql", { preset: preset.id }).then(function (j) { exploreCache[preset.id] = j; show(preset, j); })
        .catch(function (e) { out.innerHTML = '<div class="msg"><b>That question could not be answered right now.</b>' + esc(e.message) + "</div>"; })
        .then(function () { Array.prototype.forEach.call(grid.querySelectorAll("button"), function (b) { b.disabled = false; }); });
    }
    getJSON("/sql/presets").then(function (p) {
      grid.innerHTML = p.presets.map(function (x) { return '<button type="button" class="qbtn" data-id="' + esc(x.id) + '" aria-pressed="false"><b>' + esc(x.title) + "</b><span>" + esc(x.about) + "</span></button>"; }).join("");
      Array.prototype.forEach.call(grid.querySelectorAll("button"), function (b) {
        b.onclick = function () { ask(p.presets.filter(function (q) { return q.id === b.dataset.id; })[0]); };
      });
      var first = p.presets.filter(function (q) { return q.id === (exploreCurrent || p.presets[0].id); })[0] || p.presets[0];
      ask(first);
    }).catch(function (e) { grid.innerHTML = ""; out.innerHTML = '<div class="msg"><b>The data explorer is not set up on this server.</b>' + esc(e.message) + "</div>"; });
  }

  page({
    path: "/", title: "Overview", heading: "Overview", lede: "",
    ambient: function () { return M.worst(allIds()); },
    body: function (view) {
      var inHw = M.REGIONS.filter(function (r) { return M.stateOf(r.id).inHw; }).map(function (r) { return r.name; });
      var al = M.alertsNow();
      var line = !inHw.length ? "No marine heatwave right now." : inHw.length === 1 ? inHw[0] + " is in a marine heatwave." : inHw.join(" and ") + " are in a marine heatwave.";
      line += al.length ? " An early warning is active for " + al.map(function (a) { return M.name(a.id); }).join(" and ") + "." : " No early warnings are active.";
      var cards = M.REGIONS.map(function (r) {
        var st = M.stateOf(r.id);
        return '<article class="card" data-state="' + st.kind + '" data-region="' + r.id + '"><a class="card__name" href="#/conditions" data-region="' + r.id + '">' + r.name + '</a><p class="card__state">' + esc(M.stateWords(st)) + "</p>" +
          (st.ok ? M.dial(st) : "") + '<div class="pills" aria-label="Risk of a new heatwave">' + M.HORIZONS.map(function (h) { return M.pill(r.id, h); }).join("") + "</div>" +
          '<p class="card__foot">' + (st.date ? "As of " + M.fmtDate(st.date, "short") + "." + (M.isLate(st.date) ? " NOAA has not published newer data yet." : "") : "") + "</p></article>";
      }).join("");

      // live previews for the tiles
      var top = M.REGIONS.map(function (r) { return M.stateOf(r.id); }).filter(function (s) { return s.ok; }).sort(function (a, b) { return (b.anom || -9) - (a.anom || -9); })[0];
      var spark = top ? M.spark((M.D.series[top.id].anom || []).slice(-120)) : "";
      var hot = null; M.REGIONS.forEach(function (r) { M.HORIZONS.forEach(function (h) { var s = (M.D.scores[r.id] || {})[h]; if (s && (!hot || s.probability > hot.s.probability)) hot = { id: r.id, s: s }; }); });
      var bars = hot ? '<div class="mini-bars" aria-hidden="true">' + M.HORIZONS.map(function (h) { var s = (M.D.scores[hot.id] || {})[h]; return s ? '<i class="' + (s.onset_alert ? "is-alert" : "") + '" style="height:' + Math.max(6, s.probability * 100) + '%"></i>' : ""; }).join("") + "</div>" : "";
      var yr = perYear(12), ymax = Math.max.apply(null, yr.concat([1]));
      var ybars = '<div class="mini-bars" aria-hidden="true">' + yr.map(function (n) { return '<i style="height:' + Math.max(6, n / ymax * 100) + '%"></i>'; }).join("") + "</div>";
      var total = 0, first = 9999; M.REGIONS.forEach(function (r) { var h = M.D.hw[r.id]; if (h) { total += h.events.length; h.events.forEach(function (e) { first = Math.min(first, +e.start.slice(0, 4)); }); } });
      var ba = bestAuc(), mode = M.D.alerts && M.D.alerts.latest_mode, nlog = M.D.alerts ? M.D.alerts.entries.length : 0;
      var tile = function (href, title, text, liveText, liveViz) { return '<a class="tile" href="' + href + '"><h3>' + title + ARROW + "</h3><p>" + text + '</p><div class="tile__live"><span>' + liveText + "</span>" + (liveViz || "") + "</div></a>"; };

      view.innerHTML =
        '<section class="hero"><div class="hero__text"><h1>Know when the sea off India is about to overheat.</h1>' +
        '<p class="hero__lede">Ushma follows sea-surface temperature in the Arabian Sea, the Bay of Bengal and along the Indian coast every day. It flags marine heatwaves as they happen, and scores the risk of a new one starting one, two and four weeks ahead.</p>' +
        '<div class="hero__live"><b>Right now</b>' + esc(line) + '</div>' +
        '<div class="hero__cta"><a class="btn" href="#/forecast">See the forecast ' + ARROW + '</a><a class="btn btn--ghost" href="#/about">How it works</a></div></div>' +
        '<div class="cards">' + cards + '</div><svg class="horizon" id="horizon" viewBox="0 0 1000 80" preserveAspectRatio="none" aria-hidden="true"></svg></section>' +
        '<section class="lane lane--brief"><div class="brief" id="brief"><div class="brief__head"><h2>Today\'s briefing</h2><span id="brief-src"></span></div><div id="brief-body" class="brief__body"><i class="sk"></i><i class="sk"></i><i class="sk sk--short"></i></div><div id="brief-foot"></div></div></section>' +
        '<section class="lane"><h2>What Ushma does</h2><p class="lane__lede">Three jobs, in plain terms.</p><div class="three">' +
        "<div><h3>It watches the sea every day</h3><p>New sea-surface temperatures from NOAA arrive daily at noon India time. Ushma compares each day with what is normal for that date, and flags a marine heatwave when the sea stays unusually warm for five days in a row.</p></div>" +
        "<div><h3>It warns before a heatwave starts</h3><p>Each week a random forest model scores the risk of a new heatwave one, two and four weeks ahead. When a score reaches its alert level, one email goes out for that expected heatwave.</p></div>" +
        "<div><h3>It shows how often it is right</h3><p>Every forecast comes with its track record on past weeks: accuracy, precision, recall, F1 and ROC AUC. The skill is modest, and the site says so rather than hiding it.</p></div></div></section>" +
        '<section class="lane"><h2>Look around</h2><p class="lane__lede">Choose regions and a time span once. They carry across every page.</p><div class="tiles">' +
        tile("#/conditions", "Conditions", "Temperature history for any region and period, day by day.", top ? esc(top.name) + " is " + M.sign(top.anom) + " °C vs usual" : "", spark) +
        tile("#/forecast", "Forecast", "The risk of a new heatwave in 1, 2 and 4 weeks.", al.length ? al.length + (al.length === 1 ? " region has" : " regions have") + " an alert" : "No alerts active", bars) +
        tile("#/accuracy", "Accuracy", "Accuracy, precision, recall, F1 and ROC AUC for every forecast.", ba.best ? "Best ROC AUC " + ba.best.v.toFixed(2) : "Not available yet") +
        tile("#/alerts", "Alerts", "What has been sent, and when an alert fires.", mode === "send" ? "Alert emails are on" : mode === "log" ? "Test mode: " + nlog + " decisions logged" : "No runs recorded yet") +
        tile("#/heatwaves", "Past heatwaves", "Every recorded event since " + (first < 9999 ? first : 1991) + ", with timeline and strength.", total ? total + " events recorded" : "", ybars) +
        tile("#/about", "How it works", "The data, the method, and where they stop being reliable.", "Read before relying on a number") +
        '</div></section>';
    },
    after: function () {
      var cards = Array.prototype.slice.call(document.querySelectorAll(".card"));
      var ids = allIds();
      var dflt = function () { var w = M.worst(ids); return ids.filter(function (id) { return M.stateOf(id).kind === w; })[0]; };
      loadBriefing();
      var rest = function () { M.skyPreview(null); M.horizon(dflt()); };
      rest();
      cards.forEach(function (c) {
        var on = function () { M.skyPreview(c.dataset.state); M.horizon(c.dataset.region); };
        c.addEventListener("pointerenter", on); c.addEventListener("focusin", on);
        c.addEventListener("pointerleave", rest); c.addEventListener("focusout", rest);
        c.querySelector(".card__name").addEventListener("click", function () { M.F.regions = [c.dataset.region]; try { sessionStorage.setItem("ushma-filters", JSON.stringify(M.F)); } catch (e) {} });
      });
    }
  });

  // =====================================================================================
  // Conditions
  // =====================================================================================
  page({
    path: "/conditions", title: "Conditions", controls: ["regions", "days"], heading: "Conditions",
    lede: "How warm the sea is compared with what is normal for the date. Choose regions and a period with the filters.",
    body: function (view) {
      var ids = M.selected(), anom = M.F.metric !== "sst", one = ids.length === 1;
      var cards = ids.map(function (id) {
        var st = M.stateOf(id), s = M.D.series[id];
        return '<article class="rcard' + (st.inHw ? " rcard--hw" : "") + '"><h3><i style="--c:' + M.color(id) + '"></i>' + M.name(id) + '</h3><div><div class="rcard__t">' + (st.sst != null ? st.sst.toFixed(1) + "<small> °C</small>" : "n/a") + '</div><div class="rcard__a">' + M.sign(st.anom) + " °C vs usual</div></div>" + (s ? M.spark(s.anom.slice(-90)) : "") + '<p class="rcard__s">' + esc(M.stateWords(st)) + "</p></article>";
      }).join("");
      view.innerHTML = '<div class="stack"><div class="rcards">' + cards + "</div>" +
        '<div class="panel"><div class="panel__head"><h3>' + (anom ? "How far from usual" : "Sea-surface temperature") + '</h3><div class="seg seg--row" role="group" aria-label="What to plot"><button type="button" data-metric="anom" aria-pressed="' + anom + '">Compared with usual</button><button type="button" data-metric="sst" aria-pressed="' + !anom + '">Temperature</button></div></div>' +
        '<p class="panel__hint">' + (anom ? "Zero is the average for that date over 1991 to 2020. Five days in a row above the heatwave threshold counts as a marine heatwave." : "The actual temperature of the sea surface, averaged over each region. It rises and falls with the seasons, so use the other view to spot heatwaves.") + '</p>' +
        '<div class="chart" id="chart"></div><ul class="key" id="chart-key"></ul><details class="table-view"><summary>Show the plotted values as a table</summary><div class="table-scroll table-scroll--tall" id="chart-table"></div></details></div>' +
        '<div class="panel"><h3>Day by day</h3><p class="panel__hint">One column per day. Red is warmer than usual, blue is cooler. White marks underneath are days inside a marine heatwave.</p><div id="strips"></div></div>' +
        '<div class="panel"><h3>This period</h3><p class="panel__hint">Summary of the days you have chosen.</p><div class="sumgrid" id="summary"></div></div></div>';
      Array.prototype.forEach.call(view.querySelectorAll("[data-metric]"), function (b) { b.onclick = function () { M.set({ metric: b.dataset.metric }); }; });

      var series = ids.map(function (id) { var sl = M.slice(id); return { id: id, name: M.name(id), color: ids.length > 1 ? M.color(id) : "var(--ink)", dates: sl.dates, values: anom ? sl.anom : sl.sst, prov: sl.prov }; });
      var hw = one ? M.D.hw[ids[0]] : null;
      M.lineChart(M.$("chart"), M.$("chart-key"), M.$("chart-table"), {
        series: series, zero: anom, thr: anom && one && hw && hw.current ? hw.current.threshold : null,
        shade: one && hw ? hw.events : null,
        rails: !one ? ids.map(function (id) { return { color: M.color(id), spans: (M.D.hw[id] || { events: [] }).events }; }) : null,
        label: (anom ? "Temperature anomaly" : "Sea-surface temperature") + " for " + ids.map(M.name).join(", "),
        fmt: function (v, plain) { return plain ? (anom ? M.sign(v, 2) : v.toFixed(2)) : (anom ? M.sign(v, 2) + " °C vs usual" : v.toFixed(2) + " °C"); },
        insideNote: one && hw ? function (iso) { return hw.events.some(function (e) { return iso >= e.start && iso <= e.end; }) ? "<br>Inside a heatwave" : ""; } : null
      });
      M.strips(M.$("strips"), ids);

      M.$("summary").innerHTML = ids.map(function (id) {
        var s = M.rangeSummary(id); if (!s) return '<p class="na">' + M.name(id) + ": no data in this period.</p>";
        return '<div><h4 style="margin-bottom:.2rem">' + dot(id) + '</h4><table><tbody>' +
          '<tr><td>Average vs usual</td><td class="num">' + M.sign(s.avg, 2) + ' °C</td></tr>' +
          '<tr><td>Warmest day</td><td class="num">' + M.sign(s.peak, 2) + ' °C <span class="na">' + M.fmtDate(s.peakAt, "short") + '</span></td></tr>' +
          '<tr><td>Days in a heatwave</td><td class="num">' + s.hwDays + '</td></tr>' +
          '<tr><td>Heatwaves started</td><td class="num">' + s.starts + "</td></tr></tbody></table></div>";
      }).join("");
    }
  });

  // =====================================================================================
  // Forecast
  // =====================================================================================
  page({
    path: "/forecast", title: "Forecast", controls: ["regions", "horizons"], heading: "Forecast",
    lede: "The risk of a new marine heatwave starting one, two or four weeks ahead, from a random forest model retrained every week.",
    body: function (view) {
      var ids = M.selected(), hs = M.F.horizons;
      var cols = ids.map(function (id) {
        var st = M.stateOf(id), cards = hs.map(function (h) {
          var s = (M.D.scores[id] || {})[h];
          if (!s) return '<div class="fcard"><div class="fcard__head"><span class="fcard__when">' + M.WHEN[h] + '</span></div><p class="fcard__skill">No score published yet.</p></div>';
          var alert = !!s.onset_alert, now = !!s.heatwave_now;
          var verdict = now ? ["Already in a heatwave", "calm"] : alert ? ["Alert", "alert"] : ["Below the alert level", "calm"];
          var ho = ((M.D.metrics && M.D.metrics.regions[id]) || []).filter(function (r) { return r.horizon_weeks === h; })[0], w = ho && ho.hold_out;
          var skill = !w ? "No track record available yet." : !w.heatwave_starts ? "<b>Last 12 months:</b> no heatwave started, so there was nothing to catch." :
            "<b>Last 12 months:</b> caught " + w.tp + " of " + w.heatwave_starts + " heatwave " + (w.heatwave_starts === 1 ? "start" : "starts") + ", with " + w.fp + " false " + (w.fp === 1 ? "alarm" : "alarms") + ".";
          return '<div class="fcard' + (alert ? " fcard--alert" : "") + '"><div class="fcard__head"><span class="fcard__when">' + M.WHEN[h] + '</span><span class="fcard__verdict fcard__verdict--' + verdict[1] + '">' + verdict[0] + "</span></div>" +
            '<p class="panel__hint" style="margin:.1rem 0 0">Week ending ' + M.fmtDate(s.target_week_ending, "short") + "</p>" + M.gauge(s) + '<p class="fcard__skill">' + skill + '<span class="evidence">' + evidence(w) + "</span></p></div>";
        }).join("");
        return '<section class="fcol" aria-label="' + esc(M.name(id)) + '"><div class="fcol__head"><h3><i style="--c:' + M.color(id) + '"></i>' + M.name(id) + "</h3><p>" + esc(M.stateWords(st)) + (st.sst != null ? ". Now " + st.sst.toFixed(1) + " °C, " + M.sign(st.anom) + " vs usual." : "") + "</p></div>" + cards + "</section>";
      }).join("");
      var first = ids.map(function (id) { return (M.D.scores[id] || {})[hs[0]]; }).filter(Boolean)[0];
      view.innerHTML = '<div class="stack"><div class="fcols" style="grid-template-columns:repeat(' + Math.max(1, ids.length) + ',minmax(0,1fr))">' + cols + "</div>" +
        (first ? '<p class="note">Scores come from the run on ' + M.fmtDate(first.generated_at) + ", using data to the week ending " + M.fmtDate(first.based_on_week_ending) + ". They run from 0 to 1 and rank weeks by risk. They are not percentage chances. The <a href=\"#/accuracy\">accuracy page</a> has the full track record.</p>" : "") +
        '<div class="note"><strong>How an alert is decided.</strong> A look-ahead raises an alert when its score reaches the alert level and the region is not already in a heatwave. The alert level is re-chosen every week from past results, so it moves.</div></div>';
    }
  });

  // =====================================================================================
  // Accuracy
  // =====================================================================================
  var sortState = { key: null, dir: 1 };
  page({
    path: "/accuracy", title: "Accuracy", controls: ["regions", "horizons", "window"], heading: "Accuracy",
    lede: "How well the random forest did on past weeks it had not seen when it made its predictions.",
    body: function (view) {
      var D = M.D, ids = M.selected(), hs = M.F.horizons, win = M.F.window;
      if (!D.metrics) { view.innerHTML = '<div class="msg"><b>The accuracy numbers are not available.</b>' + esc(D.errors.metrics || "They appear after the first weekly training run.") + "</div>"; return; }
      var data = [];
      ids.forEach(function (id) { (D.metrics.regions[id] || []).forEach(function (r) { if (hs.indexOf(r.horizon_weeks) >= 0) data.push({ id: id, h: r.horizon_weeks, row: r, m: r[win] }); }); });
      var tp = 0, starts = 0, fp = 0, bestRow = null;
      data.forEach(function (d) { if (d.m) { tp += d.m.tp; starts += d.m.heatwave_starts; fp += d.m.fp; if (d.m.onset_roc_auc != null && (!bestRow || d.m.onset_roc_auc > bestRow.m.onset_roc_auc)) bestRow = d; } });
      var stats = '<div class="stats">' +
        '<div class="stat"><b>' + data.filter(function (d) { return d.m; }).length + "</b><span>forecasts tested</span></div>" +
        '<div class="stat"><b>' + tp + " of " + starts + "</b><span>new heatwaves caught</span></div>" +
        '<div class="stat"><b>' + fp + "</b><span>false alarms</span></div>" +
        '<div class="stat"><b>' + (bestRow ? bestRow.m.onset_roc_auc.toFixed(2) : "n/a") + "</b><span>" + (bestRow ? "best ROC AUC, " + M.name(bestRow.id) + ", " + M.WHEN_SHORT[bestRow.h] : "best ROC AUC") + "</span></div></div>";
      var cols = [
        ["region", "Region", function (d) { return M.name(d.id); }], ["h", "Look-ahead", function (d) { return d.h; }],
        ["starts", "New heatwaves", function (d) { return d.m ? d.m.heatwave_starts : null; }],
        ["accuracy", "Accuracy", function (d) { return d.m && d.m.accuracy; }], ["precision", "Precision", function (d) { return d.m && d.m.precision; }],
        ["recall", "Recall", function (d) { return d.m && d.m.recall; }], ["f1", "F1 score", function (d) { return d.m && d.m.f1; }],
        ["auc_new", "ROC AUC (new)", function (d) { return d.m && d.m.onset_roc_auc; }], ["auc_all", "ROC AUC (all)", function (d) { return d.m && d.m.roc_auc; }]
      ];
      if (sortState.key) { var c = cols.filter(function (x) { return x[0] === sortState.key; })[0]; data.sort(function (a, b) { var x = c[2](a), y = c[2](b); if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1; return (x > y ? 1 : x < y ? -1 : 0) * sortState.dir; }); }
      var head = cols.map(function (c, i) { var num = i >= 2, s = sortState.key === c[0] ? (sortState.dir > 0 ? "ascending" : "descending") : "none"; return '<th class="' + (num ? "num" : "") + '" aria-sort="' + s + '"><button type="button" data-sort="' + c[0] + '">' + c[1] + "</button></th>"; }).join("") + '<th><span class="sr">Details</span></th>';
      var meter = function (v, mark) { return v == null ? "" : '<span class="meter"><i style="width:' + Math.max(0, Math.min(1, v)) * 100 + '%"></i>' + (mark != null ? '<u style="left:' + Math.max(0, Math.min(1, mark)) * 100 + '%" title="Reference: ' + mark.toFixed(2) + '"></u>' : "") + "</span>"; };
      var body = data.map(function (d, i) {
        var m = d.m, tr = "<tr><td>" + dot(d.id) + "</td><td>" + M.WHEN[d.h] + "</td>";
        if (!m) return tr + '<td class="na" colspan="8">No scores for this window yet.</td><td></td></tr>';
        var b = m.baseline, mk = function (key) { return typeof key === "string" ? b[key] : key; };
        tr += '<td class="num">' + m.heatwave_starts + "</td>";
        [[m.accuracy, "accuracy"], [m.precision, "precision"], [m.recall, null], [m.f1, "f1"], [m.onset_roc_auc, 0.5], [m.roc_auc, 0.5]].forEach(function (x) { tr += '<td class="num">' + mdash(x[0]) + meter(x[0], x[1] == null ? null : mk(x[1])) + "</td>"; });
        tr += '<td><button type="button" class="expand" data-open="r' + i + '" aria-expanded="false">Details</button></td></tr>';
        tr += '<tr class="detail" id="r' + i + '" hidden><td colspan="10"><div class="detail__grid">' +
          "<div><b>" + m.tp + " of " + m.heatwave_starts + "</b><span>new heatwaves caught</span></div><div><b>" + m.fp + "</b><span>false alarms</span></div><div><b>" + m.fn + "</b><span>missed</span></div><div><b>" + m.tn + "</b><span>quiet weeks, no alert needed</span></div>" +
          "<div><b>" + m.eligible_weeks + "</b><span>weeks tested (not in a heatwave at the time)</span></div><div><b>" + M.n2(m.cutoff) + "</b><span>alert level used</span></div><div><b>" + M.n2(m.brier) + "</b><span>Brier score (lower is better)</span></div>" +
          "<div><b>" + mdash(b.precision) + " / " + mdash(b.recall) + " / " + mdash(b.f1) + "</b><span>precision / recall / F1 if it alerted every week</span></div></div></td></tr>";
        return tr;
      }).join("");
      var table = '<div class="panel"><div class="panel__head"><h3>' + esc(D.metrics.windows[win]) + ", random forest</h3></div>" +
        '<p class="panel__hint">One row per region and look-ahead. ROC AUC (new) scores only the weeks a new heatwave could start; ROC AUC (all) scores every week. The red marker in a bar shows what you would get by alerting every single week, so a bar that does not pass it is no better than a constant alarm. Markers on the AUC bars are at 0.50, a coin toss.</p>' +
        '<div class="table-scroll"><table><caption class="sr">Accuracy of the random forest by region and look-ahead</caption><thead><tr>' + head + "</tr></thead><tbody>" +
        (body || '<tr><td colspan="10" class="na">Choose at least one region and look-ahead.</td></tr>') + "</tbody></table></div></div>";
      var caution = '<div class="note"><strong>Read the sample size.</strong> "New heatwaves" is how many heatwaves began in the tested period. A handful of events can make any score look great or terrible by luck, so a high number on 3 events means little. Where a number is n/a it could not be worked out, for example precision when the model never alerted.</div>';
      var defs = '<div class="panel"><h3>What the columns mean</h3><p class="panel__hint">All numbers count only weeks when the region was not already in a heatwave, because those are the weeks an early warning is for.</p><dl class="defs">' +
        "<div><dt>Accuracy</dt><dd>Share of those weeks the model got right: alerted before a heatwave, or stayed quiet when none came.</dd></div>" +
        "<div><dt>Precision</dt><dd>When it alerted, how often a heatwave did follow. Low precision means many false alarms.</dd></div>" +
        "<div><dt>Recall</dt><dd>Of the heatwaves that began, how many it warned about. Low recall means missed heatwaves.</dd></div>" +
        "<div><dt>F1 score</dt><dd>A single number that balances precision and recall. It is low if either is low.</dd></div>" +
        "<div><dt>ROC AUC</dt><dd>How well the score ranks risky weeks above calm ones, whatever alert level is used. 0.50 is a coin toss and 1.00 is perfect.</dd></div>" +
        "<div><dt>Look-ahead</dt><dd>How many weeks before the week in question the forecast was made: 1, 2 or 4.</dd></div></dl></div>";
      view.innerHTML = '<div class="stack">' + stats + table + caution + defs + "</div>";
      view.querySelectorAll("[data-sort]").forEach(function (b) { b.onclick = function () { var k = b.dataset.sort; if (sortState.key === k) sortState.dir *= -1; else { sortState.key = k; sortState.dir = k === "region" || k === "h" ? 1 : -1; } M.update(); }; });
      view.querySelectorAll("[data-open]").forEach(function (b) { b.onclick = function () { var row = M.$(b.dataset.open), open = row.hidden; row.hidden = !open; b.setAttribute("aria-expanded", String(open)); b.textContent = open ? "Hide" : "Details"; }; });
    }
  });

  // =====================================================================================
  // Alerts
  // =====================================================================================
  var alertRows = 12;
  var SIGNUP = '<div class="panel signup"><h3>Get alerts by email</h3><p class="panel__hint">One email when Ushma expects a new heatwave, not one every week. You confirm your address first, and every email has an unsubscribe link.</p>' +
    '<form id="signup" novalidate><label class="sr" for="su-email">Email address</label><div class="signup__row"><input id="su-email" type="email" autocomplete="email" placeholder="name@example.com" maxlength="254"><button class="btn" type="submit">Subscribe</button></div>' +
    '<input class="hp" name="website" tabindex="-1" autocomplete="off" aria-hidden="true"><p class="signup__msg" id="su-msg" role="status"></p></form><p class="signup__count" id="su-count"></p></div>';
  page({
    path: "/alerts", title: "Alerts", controls: ["regions"], heading: "Alerts",
    lede: "When Ushma warns of a new heatwave, and a record of every weekly decision.",
    body: function (view) {
      var D = M.D, al = D.alerts || { entries: [], latest_mode: null }, ids = M.selected(), mode = al.latest_mode;
      var denied = !D.alerts && D.errors.alerts;
      var banner = denied ? "<b>The alert log could not be read.</b><p>" + esc(D.errors.alerts) + "</p>" : mode === "send" ? "<b>Alert emails are on.</b><p>Each expected heatwave sends one email to everyone subscribed to the project's alert topic.</p>" :
        mode === "log" ? "<b>Test mode.</b><p>Each week Ushma works out whether it would send an alert and writes the decision to the log. No email is sent.</p>" : "<b>No weekly runs recorded yet.</b><p>The log starts with the next weekly run, on Thursday evening India time.</p>";
      var now = ids.map(function (id) {
        var st = M.stateOf(id), hs = M.HORIZONS.filter(function (h) { var s = (D.scores[id] || {})[h]; return s && s.onset_alert; });
        var live = hs.length && !st.inHw;
        var words = st.inHw ? "In a heatwave. Alerts paused." : hs.length ? "Alert: " + hs.map(function (h) { return M.WHEN_SHORT[h]; }).join(", ") : "No alert";
        return '<div class="now__row' + (live ? " now__row--alert" : "") + '">' + dot(id) + (live ? '<span class="badge badge--alert">' + esc(words) + "</span>" : '<span class="na">' + esc(words) + "</span>") + "</div>";
      }).join("");
      var OUT = { alert: mode === "send" ? "Alert sent" : "Alert (would send)", no_alert: "No alert", suppressed_same_episode: "Held back: already alerted for this episode" };
      var entries = al.entries.filter(function (e) { return ids.indexOf(e.region) >= 0 && (!M.F.onlyAlerts || e.outcome === "alert"); });
      var rows = entries.slice(0, alertRows).map(function (e) {
        var hz = e.alerting_horizons && e.alerting_horizons.length ? e.alerting_horizons.map(function (h) { return M.WHEN_SHORT[h]; }).join(", ") : "n/a";
        var mail = e.sent ? '<span class="badge badge--ok">Sent</span>' : e.outcome === "alert" ? '<span class="badge">Not sent, test mode</span>' : '<span class="na">n/a</span>';
        return "<tr><td>" + istTime(e.at) + "</td><td>" + dot(e.region) + "</td><td>" + esc(OUT[e.outcome] || e.outcome) + "</td><td>" + esc(hz) + "</td><td>" + mail + "</td></tr>";
      }).join("");
      view.innerHTML = '<div class="stack"><div class="cols cols--rail"><div class="stack"><div class="mode">' + banner + '</div>' + SIGNUP + '<div class="panel"><h3>Right now</h3><p class="panel__hint">From the latest forecast.</p><div class="now">' + now + "</div></div></div>" +
        '<div class="panel"><div class="panel__head"><h3>Weekly log</h3><button type="button" class="chip" id="only" aria-pressed="' + !!M.F.onlyAlerts + '">Only alerts</button></div><p class="panel__hint">One line per region each week, newest first.</p>' +
        (al.entries.length ? '<div class="table-scroll"><table><thead><tr><th>Run</th><th>Region</th><th>Result</th><th>Look-ahead</th><th>Email</th></tr></thead><tbody>' + (rows || '<tr><td colspan="5" class="na">Nothing matches these filters.</td></tr>') + "</tbody></table></div>" + (entries.length > alertRows ? '<button type="button" class="more" id="more">Show ' + Math.min(20, entries.length - alertRows) + " more</button>" : "") :
          '<div class="msg"><b>Nothing logged yet.</b>' + esc(al.note || "The alert log fills as weekly runs finish.") + "</div>") + "</div></div>" +
        '<div class="panel"><h3>How an alert is decided</h3><div class="rules" style="margin-top:.8rem">' +
        "<div><h4>It must be a new heatwave</h4><p>A look-ahead is alerting when its risk score reaches its alert level and the region is not already in a heatwave.</p></div>" +
        "<div><h4>One email per episode</h4><p>One email is sent for each expected heatwave, not one per week. After sending, that region stays quiet while the same warning continues.</p></div>" +
        "<div><h4>It re-arms itself</h4><p>It re-arms when a heatwave begins, or after two weekly runs in a row with no alerting look-ahead.</p></div>" +
        "<div><h4>It is honest about misses</h4><p>The email says how the model has done before, including its false alarms, and that the score is not a percentage.</p></div></div></div></div>";
      bindSignup();
      var only = M.$("only"); if (only) only.onclick = function () { alertRows = 12; M.set({ onlyAlerts: !M.F.onlyAlerts }); };
      var more = M.$("more"); if (more) more.onclick = function () { alertRows += 20; M.update(); };
    }
  });

  // =====================================================================================
  // Past heatwaves
  // =====================================================================================
  var evSort = { key: "start", dir: -1 }, evRows = 15;
  page({
    path: "/heatwaves", title: "Past heatwaves", controls: ["regions", "years"], heading: "Past heatwaves",
    lede: "Every marine heatwave on record in the chosen regions: when, how long, how strong.",
    body: function (view) {
      var ids = M.selected(), all = [];
      ids.forEach(function (id) { ((M.D.hw[id] || {}).events || []).forEach(function (e) { all.push(Object.assign({ region: id }, e)); }); });
      var endIso = ""; ids.forEach(function (id) { var s = M.D.series[id]; if (s && s.dates[s.dates.length - 1] > endIso) endIso = s.dates[s.dates.length - 1]; });
      if (!endIso) endIso = new Date().toISOString().slice(0, 10);
      var endY = +endIso.slice(0, 4), minY = all.length ? Math.min.apply(null, all.map(function (e) { return +e.start.slice(0, 4); })) : 1991;
      var y0 = M.F.years ? endY - M.F.years + 1 : Math.min(minY, 1991), startIso = y0 + "-01-01";
      var ev = all.filter(function (e) { return e.end >= startIso; });
      var longest = ev.slice().sort(function (a, b) { return b.duration_days - a.duration_days; })[0], strongest = ev.slice().sort(function (a, b) { return b.peak_anom - a.peak_anom; })[0];
      var stat = function (n, label) { return '<div class="stat"><b>' + n + "</b><span>" + label + "</span></div>"; };
      var cols = [["region", "Region"], ["start", "Started"], ["end", "Ended"], ["duration_days", "Days"], ["peak_anom", "Peak (°C)"], ["category", "Category"]];
      ev.sort(function (a, b) { var x = a[evSort.key], y = b[evSort.key]; return (x > y ? 1 : x < y ? -1 : 0) * evSort.dir; });
      var rows = ev.slice(0, evRows).map(function (e) {
        return "<tr><td>" + dot(e.region) + "</td><td>" + M.fmtDate(e.start) + (e.ongoing ? " (ongoing)" : "") + "</td><td>" + (e.ongoing ? "n/a" : M.fmtDate(e.end)) + '</td><td class="num">' + e.duration_days + '</td><td class="num">' + M.sign(e.peak_anom, 2) + "</td><td>" + catChip(e) + "</td></tr>";
      }).join("");
      var head = cols.map(function (c) { var num = c[0] === "duration_days" || c[0] === "peak_anom"; return '<th class="' + (num ? "num" : "") + '" aria-sort="' + (evSort.key === c[0] ? (evSort.dir > 0 ? "ascending" : "descending") : "none") + '"><button type="button" data-sort="' + c[0] + '">' + c[1] + "</button></th>"; }).join("");
      view.innerHTML = '<div class="stack"><div class="stats">' + stat(ev.length, "heatwaves since " + y0) + stat(longest ? longest.duration_days + " days" : "n/a", longest ? "longest, " + M.name(longest.region) + ", " + M.fmtDate(longest.start, "month") : "longest") +
        stat(strongest ? M.sign(strongest.peak_anom, 2) + " °C" : "n/a", strongest ? "strongest peak, " + M.name(strongest.region) + ", " + M.fmtDate(strongest.start, "month") : "strongest peak") + stat(Math.round(ev.length / Math.max(1, endY - y0 + 1) * 10) / 10, "heatwaves a year, on average") + "</div>" +
        '<div class="panel"><h3>Timeline</h3><p class="panel__hint">Each bar is one heatwave. Lighter means stronger.</p><div class="chart" id="timeline"></div><div class="legend-cats">' + [1, 2, 3, 4].map(function (c) { return '<span><i style="background:var(--cat' + c + ')"></i>' + M.CATS[c] + "</span>"; }).join("") + "</div></div>" +
        '<div class="cols cols--2"><div class="panel"><h3>All events</h3><div class="table-scroll"><table><caption class="sr">Marine heatwaves</caption><thead><tr>' + head + "</tr></thead><tbody>" + (rows || '<tr><td colspan="6" class="na">No heatwaves in this period.</td></tr>') + "</tbody></table></div>" +
        (ev.length > evRows ? '<button type="button" class="more" id="more">Show ' + Math.min(25, ev.length - evRows) + " more</button>" : "") + "</div>" +
        '<div class="panel"><h3>Started per year</h3><p class="panel__hint">How many began each year.</p><div class="chart" id="peryear"></div><ul class="key" id="peryear-key"></ul></div></div></div>';
      M.timeline(M.$("timeline"), ids, startIso, endIso);
      M.yearLines(M.$("peryear"), M.$("peryear-key"), ids, y0, endY);
      view.querySelectorAll("[data-sort]").forEach(function (b) { b.onclick = function () { var k = b.dataset.sort; if (evSort.key === k) evSort.dir *= -1; else { evSort.key = k; evSort.dir = k === "region" ? 1 : -1; } evRows = 15; M.update(); }; });
      var more = M.$("more"); if (more) more.onclick = function () { evRows += 25; M.update(); };
    }
  });

  // =====================================================================================
  // How it works
  // =====================================================================================
  page({
    path: "/about", title: "How it works", heading: "How it works",
    lede: "Where the numbers come from, what they mean, and where they stop being reliable.",
    ambient: function () { return "usual"; },
    body: function (view) {
      view.innerHTML = '<div class="cols cols--2"><div class="panel"><div class="prose">' +
        "<h3>Where the data comes from</h3><p>Daily sea-surface temperature from NOAA's OISST product, averaged over each region's box. A scheduled job fetches new days every day at noon India time. The newest days are provisional and can change by a few hundredths of a degree when NOAA finalises them.</p>" +
        "<h3>What counts as a marine heatwave</h3><p>At least five days in a row with the temperature anomaly above the 90th percentile for that date, measured against the 1991 to 2020 average. Because that baseline is fixed, warming over the years means recent weeks are often flagged: more than half of recent weeks count as heatwave weeks.</p>" +
        "<h3>The forecast</h3><p>A random forest, trained weekly on data from 1991 onward, scores how likely a heatwave is to start one, two or four weeks ahead. It was chosen after testing other models, extra features and longer data against rules set in advance; none beat it clearly. The score ranks weeks from calmer to riskier. It is not a percentage chance, so 0.30 does not mean 30 per cent.</p>" +
        "<h3>How far to trust it</h3><p>Its track record is measured on past weeks it had not seen, and the last 12 months hold only a handful of heatwave starts per region. Treat \"too few events to judge\" literally. The four-week look-ahead for the Bay of Bengal is close to a coin toss, and the alert level is re-chosen every week, so it moves.</p>" +
        "<h3>Origin</h3><p>Ushma is a cloud computing course project based on a study of statistical time-series models for marine heatwave forecasting in the North Indian Ocean. It is a study, not an operational warning service.</p></div></div>" +
        '<div class="panel"><h3>How it is built on AWS</h3><p class="panel__hint">What happens from satellite reading to your screen.</p><ol class="flow">' +
        "<li><b>NOAA OISST</b>New daily readings, fetched at noon India time.</li>" +
        "<li><b>Lambda and Step Functions</b>Fetch each month's files side by side, then find the heatwaves.</li>" +
        "<li><b>S3 and Glue</b>Prepared data kept as files and catalogued so SQL can read it.</li>" +
        "<li><b>Kubernetes on EKS</b>Weekly training (one pod per region) and the alert check run as scheduled jobs.</li>" +
        "<li><b>DynamoDB and SNS</b>Scores are stored. Alerts and sign-ups go through email.</li>" +
        "<li><b>Bedrock and Athena</b>Bedrock writes the daily briefing, with a plain summary as the fallback. Athena runs the SQL explorer.</li>" +
        "<li><b>CloudFront and the API</b>Serve this website and its data from the cluster.</li></ol></div></div>";
    }
  });


  // =====================================================================================
  // Explore data (SQL on Athena)
  // =====================================================================================
  page({
    path: "/explore", title: "Explore data", heading: "Explore the data",
    lede: "Pick a question and Ushma answers it from the full daily sea-temperature record, back to 1981.",
    ambient: function () { return "usual"; },
    body: function (view) {
      view.innerHTML = '<div class="stack"><div class="panel"><h3>Pick a question</h3><div class="qgrid" id="qgrid"><span class="na">Loading questions...</span></div></div>' +
        '<div class="panel" id="qout"></div></div>';
    },
    after: bindExplore
  });

  M.start();
})();
