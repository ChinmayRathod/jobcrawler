# Job Scout architecture

Job Scout is a local Python 3.11+ application. The CLI invokes the crawl service directly. The Flask workspace and optional alert scheduler share a background CheckRunner. The app uses SQLite for snapshots, application state, check history, continuation, and alert delivery state.

| Flow | Main owners |
| --- | --- |
| CLI crawl | [cli.py](../backend/src/jobcrawler/cli.py) → [service.py](../backend/src/jobcrawler/service.py) → provider and SQLite |
| Manual web crawl | [web.py](../backend/src/jobcrawler/web.py) → [checks.py](../backend/src/jobcrawler/checks.py) → crawl service |
| Scheduled check and delivery | [alerts.py](../backend/src/jobcrawler/alerts.py) → CheckRunner → alert events and delivery → [Telegram client](../backend/src/jobcrawler/telegram.py) |
| Browse saved jobs and record applications | Flask routes → [repository.py](../backend/src/jobcrawler/repository.py) → SQLite |

The registry selects an adapter. The adapter owns employer HTTP requests, pagination and mapping. The service handles shared execution and reports errors, warnings, and counts. The repository owns job identity and snapshot writes. Both crawl output and workspace browsing use [dates.py](../backend/src/jobcrawler/dates.py) for employer-date semantics.

A failed job detail can leave earlier snapshots available. Check history, provider continuation, and Telegram delivery each have separate persistence boundaries. On restart, a running check becomes interrupted and an in-flight Telegram send can become uncertain. The [feature pages](../features/README.md) describe the corresponding resume behavior and tests.
