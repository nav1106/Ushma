# Ushma: the dashboard

site/        the website (plain HTML, CSS and JavaScript; no framework, no build step)
               index.html, styles.css, js/core.js (data, filters, router), js/charts.js (SVG drawing), js/pages.js (the 7 pages)
tools/       make_demo_data.py (INVENTED data for local preview), ui_test.py (browser tests), shots.py (screenshots)

The website is served by the API Lambda itself at  <Function URL>/app/  : the API build copies site/ into api/src/site
(with config.js set to apiBase ".", meaning "same address"). After changing anything in ui/site, copy it again:
    xcopy ui\site api\src\site /E /I /Y
    (then set api\src\site\config.js back to:  window.MHW_CONFIG = { apiBase: "." };)
and rebuild/push the API image.

## Preview on your PC with demo data
    python tools\make_demo_data.py --out demo_data
    cd ..\api\src
    $env:DATA_BACKEND="local"; $env:LOCAL_DATA_DIR="..\..\ui\demo_data"
    uvicorn app:app --port 8000
Then open http://localhost:8000/app/

## To rename the site
Search for "Ushma" in site/index.html, site/styles.css (none), site/js/pages.js and site/js/core.js.
