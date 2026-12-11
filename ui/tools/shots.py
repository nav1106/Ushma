import sys, asyncio, os
from playwright.async_api import async_playwright
# usage: shots.py <width> <scheme> route[,route...]   -> /tmp/s_<route>_<width>_<scheme>.png
async def main():
    w=int(sys.argv[1]); scheme=sys.argv[2]; routes=sys.argv[3].split(",")
    async with async_playwright() as p:
        b=await p.chromium.launch(); pg=await b.new_page(viewport={"width":w,"height":900},color_scheme=scheme)
        logs=[]; pg.on("console",lambda m: logs.append(m.type+": "+m.text) if m.type in("error","warning") else None); pg.on("pageerror",lambda e: logs.append("PAGEERROR "+str(e)))
        for r in routes:
            await pg.goto("http://localhost:8080/index.html#"+("/" if r=="home" else "/"+r)); 
            await pg.wait_for_selector("#view .hero, #view .stack, #view .cols, #view .msg", timeout=20000); await pg.wait_for_timeout(1700)
            await pg.screenshot(path=f"/tmp/s_{r}_{w}_{scheme}.png",full_page=(os.environ.get("FULL","1")=="1"))
        print("\n".join(logs) or "no console problems"); await b.close()
asyncio.run(main())
