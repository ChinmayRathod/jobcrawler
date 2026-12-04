# Local workspace and Windows operation

[web.py](../../backend/src/jobcrawler/web.py) builds the Flask app. Opportunities and Applied share [index.html](../../backend/src/jobcrawler/templates/index.html) and [app.js](../../backend/src/jobcrawler/static/app.js). Alerts has its own page and script. The workspace reads saved listings and checks from `GET /api/workspace`; the browser starts a crawl via `POST /api/checks` and polls check state. Job detail and application actions use company-qualified routes.

The launcher binds to loopback with Flask debug and reloader disabled. The app allows local hosts and requires `X-Local-Token` on POST requests. Job descriptions render as text. [Windows operation](../../WINDOWS.md) covers starting, stopping, and moving the app. See [web tests](../../backend/tests/test_web.py).

The read-only Diagnostics page polls `GET /api/diagnostics` for active workers, scheduled eligibility, cooldowns, and recent company outcomes. The response uses a fixed field list and excludes crawl parameters, error payloads, and Telegram settings. The web launcher writes lifecycle events to its terminal and a rotating local log. See [Windows operations](../../WINDOWS.md#read-the-logs-and-inspect-a-crawl) for the verification command and log options.
