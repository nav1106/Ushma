"""Browser checks for the three extra features, with the AWS-backed endpoints faked."""
import asyncio, json, os, sys
from playwright.async_api import async_playwright

BASE = os.environ.get("UI_BASE", "http://localhost:8000/app/")
fails = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ((" :: " + str(extra)) if (extra and not cond) else ""))
    if not cond: fails.append(name)

BRIEF = {"text": "The Arabian Sea is in a marine heatwave, 1.4 °C above normal.\n\nNo early warning is active.", "source": "bedrock",
         "model": "amazon.nova-lite-v1:0", "generated_at": "2026-11-29T11:00:00+00:00",
         "facts": {"regions": {"arabian_sea": {"name": "Arabian Sea", "now": {"state": "heatwave", "above_normal_c": 1.4},
                   "outlook": [{"when": "next week", "risk_score": 0.31, "early_warning": False}]}}}}
PRESETS = {"presets": [{"id": "strongest", "title": "The ten strongest heatwaves", "about": "x", "sql": "SELECT region FROM events LIMIT 10"},
                       {"id": "per_year", "title": "Heatwave days per year", "about": "y", "sql": "SELECT 1"}],
           "tables": {"daily": "One row per region per day", "events": "One row per heatwave"}, "limits": "Read-only. Up to 200 rows."}

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": 1440, "height": 900})
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
        posts = []

        async def r_brief(route): await route.fulfill(json=BRIEF)
        async def r_stats(route): await route.fulfill(json={"enabled": True, "confirmed": 2, "pending": 1})
        async def r_sub(route):
            body = json.loads(route.request.post_data); posts.append(body)
            if body["email"].startswith("bad"): await route.fulfill(status=502, json={"detail": "Email sign-up is not available right now (AuthorizationError): no"})
            else: await route.fulfill(json={"status": "pending_confirmation", "message": "Almost done. We sent a confirmation email."})
        async def r_presets(route): await route.fulfill(json=PRESETS)
        async def r_sql(route):
            body = json.loads(route.request.post_data); posts.append(body)
            if "BROKEN" in (body.get("sql") or ""): await route.fulfill(status=400, json={"detail": "COLUMN_NOT_FOUND: x"})
            else: await route.fulfill(json={"columns": ["region", "peak"], "rows": [["arabian_sea", "2.31"], ["bay_of_bengal", None]], "truncated": False,
                                             "sql": body.get("sql") or PRESETS["presets"][0]["sql"], "scanned_bytes": 20480, "engine_ms": 850})
        await pg.route("**/briefing", r_brief); await pg.route("**/subscribe/stats", r_stats); await pg.route("**/subscribe", r_sub)
        await pg.route("**/sql/presets", r_presets); await pg.route("**/sql", r_sql)

        await pg.goto(BASE); await pg.wait_for_selector(".hero")
        await pg.wait_for_function("document.querySelector('#brief-body p')")
        txt = await pg.inner_text("#brief")
        check("briefing shows text and its source", "marine heatwave" in txt and "Amazon Nova Lite on Amazon Bedrock" in txt, txt)
        check("briefing lists the facts it was given", "The facts it was given" in txt)
        await pg.screenshot(path="/tmp/x_overview.png")

        await pg.evaluate("location.hash=\'#/alerts\'"); await pg.wait_for_selector("#signup")
        await pg.wait_for_function("document.getElementById('su-count').textContent.includes('2 people')")
        await pg.fill("#su-email", "nope"); await pg.click("#signup button")
        check("bad email is caught in the page", "full email address" in await pg.inner_text("#su-msg") and not posts)
        await pg.fill("#su-email", "me@example.com"); await pg.click("#signup button")
        await pg.wait_for_function("document.getElementById('su-msg').textContent.includes('Almost done')")
        check("sign-up posts the email and shows the result", posts[-1] == {"email": "me@example.com", "website": ""} and await pg.input_value("#su-email") == "")
        await pg.fill("#su-email", "bad@example.com"); await pg.click("#signup button")
        await pg.wait_for_function("document.getElementById('su-msg').classList.contains('is-bad')")
        check("a server error is shown in words", "AuthorizationError" in await pg.inner_text("#su-msg"))
        await pg.screenshot(path="/tmp/x_alerts.png")

        await pg.evaluate("location.hash='#/explore'"); await pg.wait_for_selector("#qgrid .qbtn")
        check("explore: question cards load", await pg.locator("#qgrid .qbtn").count() == 2)
        check("explore: no SQL editor on the page", await pg.locator("textarea, #run, #sql").count() == 0)
        await pg.wait_for_selector("#qout table")
        check("explore: first question auto-runs", await pg.locator("#qout tbody tr").count() == 2 and "20.0 KB" in await pg.inner_text("#qout"), await pg.inner_text("#qout"))
        check("explore: friendly names", "Arabian Sea" in await pg.inner_text("#qout") and "Peak" in await pg.inner_text("#qout thead"))
        check("explore: null shown", "none" in await pg.inner_text("#qout tbody"))
        check("explore: sql hidden until asked", not await pg.locator("#qout details.qsql pre").is_visible())
        await pg.click("#qgrid .qbtn >> nth=1"); await pg.wait_for_function("document.querySelector('#qgrid .qbtn:nth-child(2)').getAttribute('aria-pressed')==='true'")
        check("explore: second card selected", "Heatwave days per year" in await pg.inner_text("#qout"))
        check("explore: only preset ids are sent", all(("sql" not in p) for p in posts if "preset" in p))
        await pg.screenshot(path="/tmp/x_explore.png")

        # features missing on the server: the page must still work
        q = await b.new_page(viewport={"width": 1440, "height": 900})
        for pat in ("**/briefing", "**/subscribe/stats", "**/sql/presets"):
            await q.route(pat, lambda r: r.fulfill(status=404, json={"detail": "Not Found"}))
        await q.goto(BASE); await q.wait_for_selector(".hero"); await q.wait_for_timeout(600)
        check("overview without /briefing hides the card", not await q.is_visible("#brief"))
        await q.goto(BASE + "#/explore"); await q.wait_for_selector("#qout .msg")
        check("explore without the service says so", "not set up" in await q.inner_text("#qout"))

        m = await b.new_page(viewport={"width": 390, "height": 800})
        await m.route("**/briefing", r_brief); await m.route("**/subscribe/stats", r_stats)
        await m.goto(BASE); await m.wait_for_selector("#brief-body p")
        check("no horizontal scroll on a phone (overview)", await m.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        await m.screenshot(path="/tmp/x_phone.png")
        check("no page errors", not errs, errs)
        await b.close()
    print("\nFAILED: " + ", ".join(fails) if fails else "\nALL PASSED"); sys.exit(1 if fails else 0)

asyncio.run(main())
