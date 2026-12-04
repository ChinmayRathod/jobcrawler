# Local workspace and Windows operation

[web.py](../../backend/src/jobcrawler/web.py) builds the Flask app. Opportunities and Applied share [index.html](../../backend/src/jobcrawler/templates/index.html) and [app.js](../../backend/src/jobcrawler/static/app.js). Alerts has its own page and script. The workspace reads saved listings and checks from `GET /api/workspace`; the browser starts a crawl via `POST /api/checks` and polls check state. Job detail and application actions use company-qualified routes.

The launcher binds to loopback with Flask debug and reloader disabled. The app allows local hosts and requires `X-Local-Token` on POST requests. Job descriptions render as text. [Windows operation](../../WINDOWS.md) covers starting, stopping, and moving the app. See [web tests](../../backend/tests/test_web.py).
