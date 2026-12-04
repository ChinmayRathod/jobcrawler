# Crawl execution and check history

[service.py](../../backend/src/jobcrawler/service.py) deduplicates search IDs, validates matched detail identity, saves each successful snapshot, and then classifies its employer dates. CLI output uses schema 1.1. Per-item failures preserve earlier saves, while retryable upstream errors stop the current provider and carry a retry delay.

[CheckRunner](../../backend/src/jobcrawler/checks.py) runs manual and scheduled web checks through a coordinator and bounded company pool. It stores summaries in `checks`, exposes the active check on a duplicate start, and marks leftover running rows interrupted at startup. An All-company check runs eligible children in parallel, with per-provider budgets and explicit deferred results for cooling providers. Due times and upstream cooldowns survive restart.

[Meta](../../backend/src/jobcrawler/crawlers/meta.py) opts into continuation. The runner stores provider-owned state per company and search key in `crawler_search_state`. Meta retains unexamined IDs and prioritizes new sitemap IDs. Completed check groups age out after 30 India calendar dates. Active groups and checks needed by alert observations are protected. See [service tests](../../backend/tests/test_service.py) and [web tests](../../backend/tests/test_web.py).
