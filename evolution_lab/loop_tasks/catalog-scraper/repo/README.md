# Catalog scraper

`site/` holds a development copy of the shop web app (`python site/server.py --port 8000`, config in
`site/config.json`). `scrape.py` must extract the whole catalog with Playwright; see the task statement.

    python scrape.py --base-url http://127.0.0.1:8000 --out result.json

Layout: `catalog/cli.py` (argument handling, done), `catalog/money.py` (price parsing, first draft),
`catalog/scraper.py` (browser automation, TODO).
