# Crawl execution and check history

[service.py](../../backend/src/jobcrawler/service.py) deduplicates search IDs, validates matched detail identity, saves each successful snapshot, and then classifies its employer dates. CLI output uses schema 1.1. Per-item failures preserve earlier saves, while retryable upstream errors stop the current provider and carry a retry delay.

[CheckRunner](../../backend/src/jobcrawler/checks.py) runs manual and scheduled web checks on one worker. It stores summaries in `checks`, rejects overlapping starts, and marks leftover running rows interrupted at startup. An All-company check creates child checks sequentially. Its limit applies per provider, and a provider in cooldown records a failed child while the batch advances.

[Meta](../../backend/src/jobcrawler/crawlers/meta.py) opts into continuation. The runner stores provider-owned state per company and search key in `crawler_search_state`. Meta retains unexamined IDs and prioritizes new sitemap IDs. See [service tests](../../backend/tests/test_service.py) and [web tests](../../backend/tests/test_web.py).
