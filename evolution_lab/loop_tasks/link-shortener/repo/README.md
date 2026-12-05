# shortener

A small URL shortener service (standard library only). Run it with

    python -m shortener --port 8080 --data-dir ./data --admin-token change-me-please

`shortener/` holds the beginnings of the service: routing, a plain in-memory store and the `POST /api/links`,
`GET /api/links` and redirect handlers work in a basic form. Persistence, exact URL normalization, rate limiting,
analytics, CSV export, the admin API and the admin page are still missing or wrong. The task statement lists all rules.

Tests: `python -m pytest -q` (they start the service as a subprocess).
