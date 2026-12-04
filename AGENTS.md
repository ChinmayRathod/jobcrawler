# Repository instructions

Before changing an existing feature, open its entry in the [feature index](features/README.md) and read the linked technical notes and memory.

- **Setup or operations**: Read the [documentation index](docs/README.md).
- **Provider requests or field mappings**: Read the [research index](research/README.md) and the current adapter before using historical captures.
- **Feature behavior changes**: Update the owning technical page and record material decisions or verified findings in its memory. Keep credentials and personal runtime data out of documentation.

## Purpose

Maintain Job Scout, a local Python application for crawling employer careers sites, reviewing opportunities, tracking applications, and sending optional Telegram alerts. New providers reuse the common job contract, crawl service, and SQLite repository.

## Design rules

- Target Python 3.11+. Use `requests` and the standard library unless a concrete need justifies another dependency.
- Keep provider HTTP calls and field mappings in `backend/src/jobcrawler/crawlers/`.
- Implement `JobCrawler.search()` and `JobCrawler.fetch_job()` for each new provider. Use a stable lowercase company identifier and string source job IDs.
- Return `Job` from every adapter. Keep provider response dictionaries out of the service and repository.
- Preserve the distinction between the source position ID, display requisition ID, and local database ID.
- Preserve `UNIQUE(company, job_id)` and the foreign key from `job_details.job_record_id` to `jobs.id`.
- Upsert identity and details atomically. Repeated crawls must preserve the local ID. Do not use `INSERT OR REPLACE` for job identities.
- Store useful normalized fields only. Use plain-text descriptions and ISO 8601 UTC timestamps. Missing optional fields must remain null rather than guessed values.
- Keep specific work-site policy separate from the provider's broad work arrangement. Do not interpret insight skills as required qualifications.
- Never commit personal cookies, CSRF tokens, credentials, raw browser headers, local databases, or environment files.
- Reuse HTTP sessions, set timeouts, retry only transient failures, respect retry delays, paginate, deduplicate, and honor crawl limits.
- Keep nonfatal source-count discrepancies in `warnings`, separate from request failures, and persist them in single- and All-company check summaries. Only Oracle's verified overcount behavior is tolerated; empty initial pages with positive totals, repeated pages, and pagination page caps remain errors. Meta's candidate budget is an expected coverage limit, reported with warnings and scan progress.
- Use `RetryableCrawlerError` for exhausted HTTP 503 responses and `RateLimitError` for rate limits. Both stop the current provider and persist its retry cooldown; other companies continue.
- Goldman's missing-description fallback must stay restricted to its verified Oracle Recruiting tenant and matching source job ID. Never save fabricated descriptions or follow arbitrary source URLs.
- Raise `CrawlerError` for upstream failures. Keep search/detail failures explicit in the common result. Preserve valid jobs on partial failures.
- Do not infer that unseen jobs are closed from a filtered or limited crawl.
- Keep the current snapshot design unless history is explicitly requested. Schema changes need a migration plan for existing SQLite files; `CREATE TABLE IF NOT EXISTS` does not migrate them.
- Keep changes focused. Avoid adding web frameworks, schedulers, generic plugin loaders, or extra abstraction layers without a requirement.
- The requested local UI uses Flask with plain JavaScript/CSS. Keep UI routes in `web.py`, background execution in `checks.py`, and presentation in `templates/` and `static/`. Both UI and CLI use `providers.py` as the company registry.
- New-job detection must use the actual first identity insert, not a posting date or a pre-crawl snapshot. Keep existing CLI field meanings compatible; web check metadata has its own response.
- Preserve the additive `checks` table and existing user data. Persist failures distinctly from a successful check that found zero new jobs. Preserve saved listings on upstream failures.
- Keep Windows setup in `start-app.bat`; `start-app.cmd` is a compatibility entry point. Resolve the project relative to the launcher, validate Python 3.11+, recreate environments on new devices, preserve local data, and never copy or print Telegram secrets.
- Keep Windows start/stop instructions in `WINDOWS.md`. `stop-app.bat` uses `scripts/stop-app.ps1` to match this project's virtual-environment executable and the exact web module before stopping its process tree. Never terminate all Python processes or an arbitrary port owner; stopping must preserve saved data and alert preferences.
- Keep the app bound to loopback, serve local assets, render descriptions as text, and require the local action token for POST requests. Do not turn on Flask debug mode in the launcher.
- Use the bounded CheckRunner pool for `all` company checks. Keep job identities company-qualified, report per-company failures, respect each provider's cooldown, and interpret the job limit per company.
- Opt-in crawlers may expose provider-owned `search_state` and small `scan_progress` metadata. CheckRunner persists continuation per company and search criteria in `crawler_search_state`; cutoffs and per-run budgets do not reset it. Commit continuation only after fetched snapshots are saved. Meta tracks remaining IDs, handles sitemap changes, and prioritizes new IDs while preserving its request cap.
- The workspace refreshes while idle as well as during checks, so scheduled results replace stale notices. Include the check time in summaries and retain eligible history for 30 India calendar dates.
- Keep applied status in `job_state`, separate from crawled details. Refreshing jobs must never clear an applied mark; the main collection hides applied jobs and the Applied page supports undo.
- Label locally observed updates as “Updated here.” Change that timestamp only for first saves or changed core job fields, never for an identical crawl or optional insight differences. Do not claim it is an employer-update date.

- Use `dates.py` for inclusive employer-date filtering, India-time comparisons, sorting, and future alert eligibility. Never use local `updated_at`, `fetched_at`, or discovery time to qualify a job.
- Keep verified date-only values in `posted_on` / `employer_updated_on`; do not invent UTC instants. Preserve nulls for unverified source dates.
- Persist all fetched snapshots; filtered results separate matching and undated jobs while keeping older jobs in storage. Preserve scan caps, and do not stop on the first older posting when recent employer updates may appear later.
- Schema 1.1 adds employer date fields and filter summaries. Database migrations are additive; Applied history stays independent of the Opportunities date filter.
- Telegram automation lives in `alerts.py`, using the same `CheckRunner` as manual searches. Keep one application process per database and one active crawl per company. Preserve upstream cooldowns and durable alert observations on restart.
- Recalculate `yesterday()` for every scheduled run. Persist alert observations and delivery events atomically, keeping a monotonic employer-update baseline separate from the replaceable job snapshot. First enable baselines existing jobs; UI first-insert semantics remain unchanged.
- Deduplicate by stable job identity plus `notification_key()` employer version. Recheck applied state, dates, and settings revision before every send; never use local timestamps as employer dates. Allow undated jobs through the new-job path only.
- Persist outbox attempts and receipts. Honor Telegram retry delays; after ambiguous HTTP outcomes or a crash during sending, mark delivery uncertain and require explicit manual retry. Telegram sendMessage has no idempotency key: do not claim exactly-once delivery.
- Keep bot secrets out of SQLite, JSON responses, message history, and logs. Use `telegram_token.py` (Windows DPAPI or environment override), fixed Telegram endpoints, bounded timeouts, and sanitized transport errors. Never log an HTTP URL containing a bot token.
- Alert settings and outbox migrations are additive. Preserve identities, application marks, active checks, and alert deduplication keys. Follow the documented retention policy for historical rows. Offline tests inject Telegram transport and a clock; never send real notifications as part of tests.

## Validation

Install with `python -m pip install -e ./backend` in a local virtual environment, then run:

```text
python -m unittest discover -s backend/tests -v
```

Unit tests must be offline. Use synthetic fixtures with verified provider field names. Cover response mapping, pagination, malformed responses, duplicates, and partial failures for new adapters. Keep shared persistence tests covering stable IDs, company separation, foreign keys, and transaction rollback.

When changing provider endpoints or response mappings, use a small live smoke check when network access is available, and report whether live verification succeeded. Do not run large crawls merely to validate a code change.

Update `README.md` and `docs/response.example.json` when changing the public response or usage. Review schema-version compatibility before changing existing field names or meanings.
