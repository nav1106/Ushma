"""End-to-end checks of the dashboard in a real browser. Needs the demo API on :8000 and the site on :8080."""
import asyncio, json
from playwright.async_api import async_playwright

import os
BASE = os.environ.get("UI_BASE", "http://localhost:8080/index.html")
fails = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ((" -> " + str(extra)) if not cond else ""))
    if not cond: fails.append(name)

async def pressed(pg, k):
    return await pg.evaluate("(k)=>[...document.querySelectorAll(`#filters button[data-k='${k}'][aria-pressed='true']`)].map(b=>b.dataset.v)", k)

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(); ctx = await b.new_context(viewport={"width":1280,"height":900}); pg = await ctx.new_page()
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        await pg.goto(BASE); await pg.wait_for_selector(".card")
        # --- the front door
        check("landing: headline, 3 region cards, 6 tiles", await pg.locator(".hero h1").count() == 1 and await pg.locator(".card").count() == 3 and await pg.locator(".tile").count() == 6)
        check("landing: no sidebar", not await pg.is_visible("#side"))
        check("landing: scene is a heatwave (demo data has one)", await pg.get_attribute("#sky","data-state") == "heatwave")
        await pg.hover(".card[data-region='indian_coast']"); await pg.wait_for_timeout(200)
        check("hovering a card previews its sea in the scene", await pg.get_attribute("#sky","data-state") == "usual")
        await pg.mouse.move(5, 5); await pg.wait_for_timeout(200)
        check("scene returns when the pointer leaves", await pg.get_attribute("#sky","data-state") == "heatwave")
        check("landing lists accuracy numbers", "Best ROC AUC" in await pg.inner_text(".tiles"))
        await pg.click(".tile[href='#/conditions']"); await pg.wait_for_function("document.querySelector('#page-title') && document.querySelector('#page-title').textContent=='Conditions'")
        check("sidebar appears off the landing page", await pg.is_visible("#side"))
        check("alerts badge shows the number of regions with an alert", (await pg.inner_text("#alert-count")).strip() == "2", await pg.inner_text("#alert-count"))
        # --- navigation: every page opens, nav marks it, title and heading change
        for route, h1 in [("conditions","Conditions"),("forecast","Forecast"),("accuracy","Accuracy"),("alerts","Alerts"),("heatwaves","Past heatwaves"),("about","How it works")]:
            await pg.click(f"#nav a[data-route='/{route}']"); await pg.wait_for_function("t=>document.querySelector('#page-title') && document.querySelector('#page-title').textContent.startsWith(t)", arg=h1)
            await pg.wait_for_selector("#view .stack, #view .cols", timeout=5000)
            cur = await pg.get_attribute(f"#nav a[data-route='/{route}']", "aria-current")
            check(f"nav to {route}", cur == "page" and h1 in await pg.title())
        await pg.click("#nav a[data-route='/']"); await pg.wait_for_selector(".hero"); await pg.wait_for_function("getComputedStyle(document.getElementById('side')).visibility=='hidden'"); check("overview via the sidebar hides it again", await pg.is_visible(".hero h1"))
        await pg.click(".topbar__links a[href='#/forecast']"); await pg.wait_for_selector(".fcol"); check("landing quick link opens the forecast", True)
        await pg.go_back(); await pg.wait_for_selector(".hero"); await pg.click(".tile[href='#/conditions']"); await pg.wait_for_selector("#chart svg")
        check("Back button works", True)
        await pg.click("#nav a[data-route='/']"); await pg.wait_for_selector(".hero")
        # --- card -> conditions with only that region
        await pg.click(".card[data-region='bay_of_bengal'] .card__name"); await pg.wait_for_selector("#chart svg")
        check("scene follows the chosen region", await pg.get_attribute("#sky","data-state") == "heatwave")
        check("card link selects that region only", await pressed(pg,"regions") == ["bay_of_bengal"], await pressed(pg,"regions"))
        check("single region shows threshold line", await pg.locator(".thr-line").count() == 1)
        # --- cannot deselect the last region
        await pg.click("#filters button[data-v='bay_of_bengal']")
        check("last region cannot be turned off", await pressed(pg,"regions") == ["bay_of_bengal"])
        # --- add regions, multi-series
        await pg.click("#filters button[data-v='arabian_sea']"); await pg.click("#filters button[data-v='indian_coast']")
        await pg.wait_for_function("document.querySelectorAll('#chart .line').length>=3")
        check("three regions -> three lines, legend, end labels", await pg.locator("#chart .line:not(.line--prov)").count() == 3 and await pg.locator("#chart-key li").count() >= 3 and await pg.locator(".end-label").count() == 3)
        check("threshold hidden for several regions", await pg.locator(".thr-line").count() == 0)
        # --- tooltip on chart
        box = await pg.locator("#chart svg").bounding_box(); await pg.mouse.move(box["x"]+box["width"]*0.5, box["y"]+box["height"]*0.4)
        tip = await pg.inner_text("#tip") if await pg.is_visible("#tip") else ""
        check("chart tooltip lists all three regions", all(n in tip for n in ["Arabian Sea","Bay of Bengal","Indian Coast"]), tip)
        # --- periods
        for days, rows in [(30,30),(90,90),(180,180)]:
            await pg.click(f"#filters button[data-k='days'][data-v='{days}']")
            await pg.wait_for_function("n=>document.querySelectorAll('#chart-table tbody tr').length==n", arg=rows)
            check(f"period {days} days -> {rows} table rows", True)
        await pg.click("#filters button[data-v='custom']"); check("custom shows date inputs", await pg.is_visible("#d-from"))
        await pg.fill("#d-from","2026-06-01"); await pg.fill("#d-to","2026-06-10")
        await pg.wait_for_function("document.querySelectorAll('#chart-table tbody tr').length==10")
        check("custom dates -> 10 days", True)
        await pg.fill("#d-from","2026-06-20"); await pg.fill("#d-to","2026-06-10"); await pg.wait_for_timeout(300)
        check("reversed dates are ignored (still 10 days)", await pg.locator("#chart-table tbody tr").count() == 10)
        await pg.click("#filters button[data-k='days'][data-v='365']"); check("custom inputs hide again", not await pg.is_visible("#d-from"))
        # --- metric toggle
        await pg.click("[data-metric='sst']"); await pg.wait_for_selector("#view h3:text('Sea-surface temperature')")
        check("temperature view has no zero line", await pg.locator(".zero-line").count() == 0)
        await pg.click("[data-metric='anom']")
        # --- filters follow across pages
        await pg.click("#filters button[data-v='arabian_sea']"); await pg.click("#filters button[data-k='days'][data-v='90']")
        await pg.click("#nav a[data-route='/forecast']"); await pg.wait_for_selector(".fcol")
        check("forecast keeps region choice", await pressed(pg,"regions") == ["bay_of_bengal","indian_coast"], await pressed(pg,"regions"))
        check("forecast shows 2 regions x 3 look-aheads", await pg.locator(".fcard").count() == 6)
        await pg.click("#filters button[data-k='horizons'][data-v='1']"); await pg.click("#filters button[data-k='horizons'][data-v='2']")
        await pg.wait_for_function("document.querySelectorAll('.fcard').length==2")
        check("look-ahead filter -> 2 cards", True)
        await pg.click("#nav a[data-route='/conditions']"); await pg.wait_for_selector("#chart svg")
        check("period choice follows back to conditions", await pressed(pg,"days") == ["90"], await pressed(pg,"days"))
        # --- accuracy
        await pg.click("#nav a[data-route='/accuracy']"); await pg.wait_for_selector("table")
        check("accuracy rows = regions x look-aheads", await pg.locator("tbody tr:not(.detail)").count() == 2, await pg.locator("tbody tr:not(.detail)").count())
        await pg.click("#filters button[data-k='horizons'][data-v='1']"); await pg.click("#filters button[data-k='horizons'][data-v='2']"); await pg.click("#filters button[data-k='regions'][data-v='arabian_sea']")
        await pg.wait_for_function("document.querySelectorAll('tbody tr:not(.detail)').length==9")
        check("accuracy filters -> 9 rows", True)
        hdr = await pg.inner_text("#view .panel__head h3"); await pg.click("#filters button[data-v='all_window']")
        await pg.wait_for_function("h=>document.querySelector('#view .panel__head h3').textContent!=h", arg=hdr)
        check("window switch changes heading", "4 years" in await pg.inner_text("#view .panel__head h3"))
        await pg.click("button[data-sort='f1']"); f1 = await pg.eval_on_selector_all("tbody tr:not(.detail) td:nth-child(7)", "els=>els.map(e=>parseFloat(e.textContent))")
        check("sort by F1 descending", f1 == sorted(f1, reverse=True), f1)
        await pg.click("button[data-sort='f1']"); f1 = await pg.eval_on_selector_all("tbody tr:not(.detail) td:nth-child(7)", "els=>els.map(e=>parseFloat(e.textContent))")
        check("click again -> ascending", f1 == sorted(f1), f1)
        await pg.click("tbody .expand >> nth=0"); check("details row opens", await pg.is_visible("tr.detail:not([hidden])"))
        txt = await pg.inner_text("tr.detail:not([hidden])"); check("details show hits/false alarms/misses", all(k in txt for k in ["false alarms","missed","caught"]), txt)
        # --- alerts
        await pg.click("#nav a[data-route='/alerts']"); await pg.wait_for_selector(".mode")
        n_all = await pg.locator("tbody tr >> nth=0").count()
        await pg.click("#only"); await pg.wait_for_timeout(300)
        rows = await pg.eval_on_selector_all(".panel:has(#only) tbody tr td:nth-child(3)", "els=>els.map(e=>e.textContent)")
        check("only-alerts filter", rows and all(r.startswith("Alert") for r in rows), rows)
        check("alerts say test mode", "Test mode" in await pg.inner_text(".mode"))
        # --- heatwaves
        await pg.click("#nav a[data-route='/heatwaves']"); await pg.wait_for_selector("#timeline svg")
        t10 = await pg.inner_text("#view .stat >> nth=0"); await pg.click("#filters button[data-k='years'][data-v='0']")
        await pg.wait_for_function("t=>document.querySelector('#view .stat').textContent!=t", arg=t10)
        check("years filter changes event count", "since 19" in await pg.inner_text("#view .stat >> nth=0"))
        await pg.click("button[data-sort='duration_days']"); d = await pg.eval_on_selector_all("tbody tr td:nth-child(4)", "e=>e.map(x=>+x.textContent)")
        check("events sort by length", d == sorted(d, reverse=True) or d == sorted(d), d[:5])
        await pg.click("#more"); check("show more adds rows", await pg.locator("tbody tr").count() > 15)
        await pg.hover("#timeline .ev >> nth=3"); check("timeline tooltip", "days" in await pg.inner_text("#tip"))
        # --- phone: no sideways scroll, and the sidebar is a drawer
        await pg.set_viewport_size({"width":390,"height":800})
        for r in ["", "conditions","forecast","accuracy","alerts","heatwaves","about"]:
            await pg.goto(BASE+"#/"+r); await pg.reload(); await pg.wait_for_selector("#view .hero, #view .stack, #view .cols"); await pg.wait_for_timeout(300)
            over = await pg.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
            check(f"no sideways scroll on phone: /{r}", over <= 1, over)
        await pg.goto(BASE+"#/forecast"); await pg.reload(); await pg.wait_for_selector(".fcol")
        check("phone: sidebar is closed at first", not await pg.is_visible("#side"))
        check("phone: filter summary button in the page head", "Change" in await pg.inner_text("#ctx"))
        await pg.click("#menu"); await pg.wait_for_function("document.getElementById('side').classList.contains('is-open')")
        check("phone: menu opens the drawer with nav and filters", await pg.is_visible("#nav") and await pg.is_visible("#filters"))
        await pg.click("#filters button[data-v='indian_coast']"); await pg.keyboard.press("Escape")
        await pg.wait_for_function("!document.getElementById('side').classList.contains('is-open')")
        check("phone: filters work from the drawer, Escape closes it", await pg.locator(".fcol").count() == 2, await pg.locator(".fcol").count())
        await pg.click("#ctx"); await pg.wait_for_function("document.getElementById('side').classList.contains('is-open')"); await pg.click("#scrim", position={"x":380,"y":400})
        await pg.wait_for_function("!document.getElementById('side').classList.contains('is-open')"); check("phone: tapping outside closes the drawer", True)
        await pg.click("#menu"); await pg.click("#nav a[data-route='/accuracy']"); await pg.wait_for_selector("table")
        await pg.wait_for_function("getComputedStyle(document.getElementById('side')).visibility=='hidden'"); check("phone: choosing a page closes the drawer", True)
        check("no console errors", not errs, errs)

        # ---------- failure modes (responses edited on the way) ----------
        async def edited(mutate, route_name, probe):
            c2 = await b.new_context(viewport={"width":1280,"height":900}); q = await c2.new_page(); e2 = []
            q.on("pageerror", lambda e: e2.append(str(e)))
            async def handle(route):
                resp = await route.fetch(); body = await resp.json(); mutate(body); await route.fulfill(response=resp, json=body)
            await q.route("**/bootstrap*", handle)
            await q.goto(BASE+"#/"+route_name); await q.wait_for_selector("#view .hero, #view .stack, #view .cols, #view .msg", timeout=15000); await q.wait_for_timeout(500)
            await probe(q, e2); await c2.close()
        def no_alerts(d): d["alerts"] = {"entries": [], "latest_mode": None, "note": "No alert runs have been recorded yet. The log starts with the next weekly run."}
        async def p1(q, e): check("alerts page, empty log", "next weekly run" in await q.inner_text("#view") and not e, e)
        await edited(no_alerts, "alerts", p1)
        def no_metrics(d): d["metrics"] = None; d["errors"]["metrics"] = "No model scores published yet."
        async def p2(q, e): check("accuracy page, no metrics", "not available" in await q.inner_text("#view") and not e, e)
        await edited(no_metrics, "accuracy", p2)
        async def p2b(q, e): check("forecast page without metrics still renders", await q.locator(".fcard").count() == 9 and not e, e)
        await edited(no_metrics, "forecast", p2b)
        def one_region_missing(d): d["history"]["regions"].pop("indian_coast"); d["heatwaves"]["indian_coast"] = None; d["models"]["regions"]["indian_coast"] = []
        async def p3(q, e): check("a region with no data does not break the overview", await q.locator(".card").count() == 3 and not e, e)
        await edited(one_region_missing, "", p3)
        async def p3b(q, e): check("conditions with a missing region", await q.locator("#chart svg").count() == 1 and not e, e)
        await edited(one_region_missing, "conditions", p3b)
        def nothing(d): d["history"] = None; d["heatwaves"] = {k: None for k in d["heatwaves"]}; d["errors"]["history"] = "No daily data has been published yet."
        async def p4(q, e): check("no data at all -> a clear message", "could not load" in (await q.inner_text("#view")).lower() and not e, e)
        await edited(nothing, "", p4)
        def send_mode(d): d["alerts"]["latest_mode"] = "send"; d["alerts"]["entries"][0].update({"outcome":"alert","sent":True})
        async def p5(q, e): t = await q.inner_text("#view"); check("send mode wording", "emails are on" in t.lower() and "Sent" in t, t[:200])
        await edited(send_mode, "alerts", p5)
        # server down entirely
        c3 = await b.new_context(); q = await c3.new_page(); await q.route("**/bootstrap*", lambda r: r.abort()); await q.goto(BASE); await q.wait_for_selector("#view .msg", timeout=10000)
        check("API unreachable -> message", "Could not reach" in await q.inner_text("#view")); await c3.close()
        await b.close()
    print("\nFAILED:", fails) if fails else print("\nALL PASSED")
asyncio.run(main())
