# Parallel career-site crawling implementation plan

Status: implementation in place. Live pilot and provider calibration pending. See the [glossary](../GLOSSARY.md), [scheduling ADR](adr/0001-schedule-company-crawls-by-eligibility.md), and [upstream limits and alerts ADR](adr/0002-share-upstream-limits-and-capture-alerts-per-company.md).

## Target behavior

- One local application process coordinates manual and Telegram-triggered work through CheckRunner. Standalone CLI crawls run separately from the app in this release.
- Dispatch the oldest eligible company into a bounded thread pool. Start the pilot with up to four workers and provide a one-worker mode. Keep one active crawl and at most one pending scheduled crawl per company. Coalesce missed intervals and use stable tie-breaking when due times match.
- A configured 15-minute Microsoft cadence measures start to start. A manual check can run ahead of its scheduled due time, counts toward the next due time, respects shared upstream limits, and returns the existing check when the company is already running. Track actual freshness independently.
- Stagger scheduled initial due times. Eligibility combines due time, active work, cooldown, and worker availability. Deferred work stays with the coordinator. A batch closes with per-company outcomes and a retry time for deferred companies. Scheduled deferrals retain their profile and due occurrence. A manual-only deferral does not enroll a company for recurring checks.
- Bound each crawl by job count, pages, outbound attempts, and elapsed time. Preserve saved snapshots and report limited coverage distinctly from failed and deferred work. Keep Meta continuation and validate progress before introducing continuation for other providers.

The local launcher accepts `--crawl-workers`, `--crawl-cadence`, `--crawl-attempts`, and `--crawl-seconds`. Their defaults are 4, 900 seconds, 250 attempts, and 180 seconds. Use `--crawl-workers 1` for the sequential baseline. An optional `--crawl-config` JSON file accepts an `upstream_groups` object mapping hostnames to group names and a `provider_limits` object keyed by company. Each provider can override `cadence`, `attempts`, and `seconds`.

The first release retains the existing active parent-check guard. Company workers within that parent run in parallel. Manual requests arriving during another active parent use the existing busy response, which identifies the active check.

## 1. Make every HTTP attempt visible

Owner: [common transport](../backend/src/jobcrawler/crawlers/common.py) and crawler adapters. Route Microsoft's direct call and audit alternate detail paths, retries, and redirects. Admit each outbound attempt through the limiter, group destinations by host by default, and allow explicit grouping for verified shared quotas. Start with one in-flight request per group and enforce existing adapter delays as minima. Acquire outbound admission without holding scheduler or database locks. Release permits on success, exceptions, and rejected redirects.

Handle the first HTTP or embedded API 429 as a cooldown. Honor Retry-After when supplied and use bounded, jittered backoff when absent. Persist the group's cooldown, return results already saved, and release the worker. Use distinct bounded handling for transient 503s. Count retries and redirect hops against the attempt budget, use monotonic time for elapsed budgets, and limit timeouts to remaining work time. Enforce cancellation at transport boundaries. Treat shutdown deadlines as cooperative because a blocking HTTP call can outlast a nominal timeout.

Exit criterion: fake transports and clocks demonstrate that all request paths obey group limits, a cooled group cannot initiate another attempt, and a separate group continues. Disable hidden retries before enabling concurrent crawls.

## 2. Parallelize company checks

Owner: [CheckRunner](../backend/src/jobcrawler/checks.py). Keep start, get, active, and history as the interface. A coordinator selects eligible work and owns parent aggregation. Workers run one company crawl each using private crawler, session, and SQLite connection instances. Avoid using a worker to wait for other tasks in the same pool. Reserve upstream capacity at dispatch where the destination is known, and defer promptly if an upstream becomes unavailable before a later request.

Initialize and migrate SQLite before starting workers. Preserve atomic first identity insert and application marks. Coalesce progress writes, commit terminal child results, and aggregate deterministically from per-child updates. Add multiple active companies and explicit deferred and coverage-limited outcomes while allowing older history rows to decode. Preserve the CLI response contract. Stop dispatch on normal shutdown and let workers reach their bounded stopping points.

Exit criterion: offline tests show overlapping company crawls, stable parent totals despite out-of-order completion, one active crawl per company, and isolated failures. Exercise job writes, alert capture writes, and UI reads together against a real temporary SQLite database. Measure contention before adding a dedicated writer.

## 3. Persist scheduling and recover cleanly

Use additive migrations for provider due state and upstream cooldown state. Persist UTC eligibility timestamps and the identity of a pending scheduled occurrence. Persist the start and cadence state before network work begins. Give scheduled dispatch injectable clock and wake-up dependencies for deterministic tests. Recover interrupted checks on startup, retain saved snapshots and committed Meta continuation, and reconstruct at most one scheduled occurrence per company. Preserve cooldowns when profiles change or the process restarts. Re-evaluate pending work against the current profile before dispatch.

Exit criterion: simulate a crash after dispatch, during persistence, and during a cooldown. Verify no duplicate active crawl, no early request, no burst of missed occurrences, and no loss of previously committed snapshots. Verify a manual run resets the next scheduled start and a deferred child cannot keep a batch open.

## 4. Capture scheduled alerts per company

Owners: [repository](../backend/src/jobcrawler/repository.py) and [alerts](../backend/src/jobcrawler/alerts.py). Persist alert observation data with the scheduled snapshot save in the same transaction, keyed to the originating crawl and settings revision. Capture can then recover from a restart without depending on whatever snapshot happens to be current. Process committed observations idempotently, serialize advancement of the employer-update baseline, and preserve the existing outbox and uncertain-delivery behavior.

Make observations available for capture when a company finishes or is recovered as interrupted, even if sibling companies are still running. Keep digest timing independent from crawl dispatch and retain the India-time cutoff associated with the crawl. Revalidate current applied state, employer-date eligibility, settings revision, and delivery keys before sending.

Exit criterion: simulate a crash between snapshot save and alert capture, then save a newer snapshot before replay. Verify the original observation remains recoverable, a later snapshot cannot regress the baseline, and final eligibility still governs delivery. Verify a delayed company cannot hold back another company's digest and replays do not duplicate logical alerts.

## 5. Pilot, observe, and roll back

1. Record the one-worker baseline with representative search profiles. Measure per-company duration and freshness, oldest eligible queue age, upstream request counts and 429s, and SQLite lock waits or failures.
2. Exercise a small provider set at up to four workers. Require the offline acceptance checks above before running bounded live checks. Compare against the baseline with the same search profiles and budgets. Expand when throughput improves and there is no sustained backlog, increase in upstream throttling, or write failure attributable to concurrency.
3. If freshness slips while the pool is saturated and upstream and database metrics remain healthy, increase the worker limit in a measured increment. If upstream cooldowns or request budgets dominate, adjust the affected groups' cadence, limits, or scan coverage.
4. Roll back concurrency by setting the pool to one worker while retaining shared pacing, durable state, and alert deduplication. Pause automation if a provider or migration needs investigation. Back up the database with the app stopped before the first migration. Test migration against an older database and verify job IDs, applied marks, check history, and delivery keys survive.

Configuration still to be calibrated during the pilot includes provider-specific attempt and time budgets, per-group spacing, and operational freshness thresholds. Four workers is a starting configuration. The 15-minute cadence is a scheduling rule, while observed freshness depends on queueing, crawl duration, coverage, and upstream availability.
