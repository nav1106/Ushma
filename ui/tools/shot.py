import sys, asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        out = sys.argv[1]; w = int(sys.argv[2]); scheme = sys.argv[3] if len(sys.argv) > 3 else "light"
        pg = await b.new_page(viewport={"width": w, "height": 900}, color_scheme=scheme, device_scale_factor=1)
        logs = []
        pg.on("console", lambda m: logs.append(m.text)); pg.on("pageerror", lambda e: logs.append("ERR " + str(e)))
        await pg.goto("http://localhost:8080/index.html"); await pg.wait_for_timeout(2500)
        if len(sys.argv) > 4: await pg.click(sys.argv[4]); await pg.wait_for_timeout(600)
        await pg.screenshot(path=out, full_page=True)
        print("\n".join(logs)); await b.close()
asyncio.run(main())
