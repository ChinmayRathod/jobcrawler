# Job Scout: complete implementation and interview guide

## Summary

Job Scout is a Python application that collects public job postings from **20 companies**, converts their different responses into a common schema, stores the latest snapshots in **SQLite**, and presents them in a local browser UI. Users can check one company or all companies, filter by verified employer posting/update dates, track applied jobs, and receive **Telegram digests** for eligible new jobs and employer updates.

The architecture is a **modular monolith**: one Python application with modules for provider adapters, domain models, orchestration, persistence, web endpoints, and notifications. Its direct runtime dependencies are **Flask** and **requests**. The frontend uses server-rendered HTML, plain JavaScript, and CSS. One background check worker and an in-process scheduler coordinate manual and ten-minute automated checks.

The central engineering challenge is preserving meaning across inconsistent, unreliable sources. A job ID is unique only within its company. Discovery time differs from employer posting time. Partial success differs from an empty successful search. Retrying an unconfirmed Telegram send can duplicate a message. The implementation represents these distinctions explicitly.

**Current boundary:** a local, single-user application, with **one app process per database**. Cloud hosting, public authentication, multiple users, distributed workers, and automatic application submission are not implemented. Later sections explain the changes those would require.

**Evidence:** this guide is based on repository code reviewed on **2026-09-22**. The existing offline suite was run during preparation: **145 tests passed**. Historical live-provider checks are documented under `research/`; preparing this guide did not run live crawls or send Telegram messages. Example values and capacity estimates are illustrative.

### A 60-second interview explanation

> I built a job discovery application that started with Microsoft and expanded to 20 companies. Each provider implements a shared crawler interface, keeping source-specific HTTP and field mapping outside the main workflow. A shared service validates identities, saves jobs transactionally, and applies one employer-date policy. SQLite separates stable identities, current descriptions, and the user's applied status. Manual and scheduled searches share one worker. Telegram alerts use persistent observations, unique event versions, and a durable delivery queue to prevent repeated logical alerts. The design favors maintainability and explicit failure reporting at local scale, with clear boundaries for future cloud and multi-user operation.

### Reading order

Start with sections 1–4 for the system overview. Sections 5–18 explain implementation. Sections 19–23 cover operations, alternatives, scaling, and evidence. Sections 24–26 support interview preparation and sharing afterward.

- [1. Problem and requirements](#1-problem-and-requirements)
- [2. Technology stack](#2-technology-stack)
- [3. Architecture and source map](#3-architecture-and-source-map)
- [4. End-to-end workflows](#4-end-to-end-workflows)
- [5. Shared contracts](#5-shared-contracts)
- [6. Patterns and design principles](#6-patterns-and-design-principles)
- [7. Database and transactions](#7-database-and-transactions)
- [8. Employer dates and sorting](#8-employer-dates-and-sorting)
- [9. HTTP and pagination](#9-http-and-pagination)
- [10. All 20 crawlers](#10-all-20-crawlers)
- [11. Meta continuation](#11-meta-continuation)
- [12. Discovery and applied jobs](#12-discovery-and-applied-jobs)
- [13. Checks and concurrency](#13-checks-and-concurrency)
- [14. UI and local API](#14-ui-and-local-api)
- [15. Automated scheduling](#15-automated-scheduling)
- [16. Notification eligibility](#16-notification-eligibility)
- [17. Telegram delivery](#17-telegram-delivery)
- [18. Security and secrets](#18-security-and-secrets)
- [19. Configuration and Windows operation](#19-configuration-and-windows-operation)
- [20. Hosting options](#20-hosting-options)
- [21. Alternatives and tradeoffs](#21-alternatives-and-tradeoffs)
- [22. Performance and growth](#22-performance-and-growth)
- [23. Testing and troubleshooting](#23-testing-and-troubleshooting)
- [24. Interview questions and answers](#24-interview-questions-and-answers)
- [25. Demo and post-interview follow-up](#25-demo-and-post-interview-follow-up)
- [26. Glossary and references](#26-glossary-and-references)

## 1. Problem and requirements

### 1.1 The problem

Checking multiple careers websites manually is repetitive. Each site has different IDs, response shapes, pagination, date formats, and location filters. Repeated searches mix new opportunities, older postings, updated positions, and jobs already applied for.

Job Scout provides one collection and workflow while retaining company identity and source application links. It discovers and tracks jobs; it does not apply to them.

### 1.2 Functional requirements

| Requirement | Implementation |
| --- | --- |
| Add companies without rewriting the app | Crawler contract, provider registry, shared service |
| Return useful common fields | Normalized `Job`, schema version `1.1` |
| Separate identity from description | `jobs` and `job_details` with stable local foreign key |
| Check one or all companies | Single-provider and sequential parent/child checks |
| Consider recent employer activity | Inclusive shared posting-or-update comparison |
| Handle unavailable dates | Separate undated section and exclusion from recent alerts |
| Track applications | Separate `job_state` and Applied page |
| Save notification criteria | One backend profile with selected companies, keywords, location, limits |
| Attempt checks every ten minutes | Persisted due time and shared background worker |
| Send useful notifications | New/update event versions, digests, retries, delivery history |
| Preserve useful partial results | Job-level commits, explicit errors and coverage warnings |
| Operate locally on Windows | Setup/start and scoped stop batch files |

### 1.3 Quality goals and scope

The design emphasizes maintainability, stable identities, bounded work, preservation of user state, explicit failures, and predictable retries. It avoids guessing employer dates or treating an upstream outage as an empty successful search.

Completeness is constrained by scan limits and source availability. A successful bounded run does not prove every vacancy or update was examined. Rate-limit handling respects known source signals; it cannot guarantee knowledge of unpublished provider quotas.

### 1.4 Evolution from the original script

The original Microsoft script duplicated requests and browser headers, embedded session data, printed raw responses, and mixed fetching with output. Repeated loops and error paths made maintenance difficult.

The application separates that work into adapters, a common contract, orchestration, persistence, UI, and delivery. The normalized model keeps useful fields while dropping telemetry, promotional content, raw headers, and unrelated payload data. This makes future changes local to the responsibility they affect.

## 2. Technology stack

Requirements come from [backend/pyproject.toml](backend/pyproject.toml). They are supported ranges, not a complete dependency lockfile.

| Technology | Actual role | Rationale |
| --- | --- | --- |
| Python `>=3.11` | Backend and tests | Strong standard library for HTTP-adjacent processing, SQLite, threads, and JSON |
| `requests >=2.32.5,<3` | Provider and Telegram HTTP | Sessions, JSON, timeouts, familiar failure handling |
| `urllib3.util.retry.Retry` | Provider retry policy through Requests adapters | Reuses established transport retry support |
| Flask `>=3.1,<4` | Local pages and JSON API | Small synchronous web layer |
| Werkzeug | Flask HTTP errors and local development server | Transitive Flask component |
| Jinja | HTML templates | Initial layout, page context, local action token |
| SQLite / `sqlite3` | Jobs, state, checks, scheduling, outbox | Transactional local storage without a server |
| Dataclasses / type annotations | Domain contracts | Explicit models without another validation dependency |
| `abc.ABC` | Crawler interface | Defines required provider operations |
| Thread pool, locks, events | Background checks and scheduler | Responsive UI with controlled work ownership |
| HTML, CSS, plain JavaScript | Browser interface | No frontend build step or Node.js requirement |
| `HTMLParser`, ElementTree | Text extraction, embedded JSON, sitemap parsing | Standard-library structured-content handling |
| `argparse` | CLI and web launcher | Argument validation, help, exit codes |
| `unittest` and fakes | Offline tests | Deterministic source, clock, and transport behavior |
| BAT / PowerShell | Windows startup and shutdown | Convenient local operation |
| DPAPI through `ctypes` | Windows token storage | Current-user encryption |
| Telegram Bot API | Chat discovery and messages | Phone-accessible delivery with receipts |
| Setuptools / editable install | Python packaging | Loads changes from the local `src` tree |

There is no React, FastAPI, Django, SQLAlchemy, Redis, Celery, Kafka, Kubernetes, or runtime browser automation engine in the current stack. Later comparisons describe possible alternatives, not existing dependencies.

The direct import of `urllib3` currently relies on its installation through Requests. Declaring it explicitly would clarify that dependency if the transport layer is maintained independently.

## 3. Architecture and source map

### 3.1 Component relationships

```mermaid
flowchart TD
    Browser[Local browser] --> Web[Flask routes]
    Web --> Runner[CheckRunner: one worker]
    Alerts[AlertManager scheduler] --> Runner
    Runner --> Service[Shared crawl service]
    CLI[Command-line entry point] --> Service
    Service --> Adapter[Selected JobCrawler]
    Adapter --> Sources[Public employer / ATS endpoints]
    Service --> Repo[JobRepository]
    Repo --> DB[(SQLite)]
    Web --> Repo
    Runner --> DB
    Alerts --> DB
    Alerts --> Transport[TelegramClient]
    Transport --> Telegram[Telegram Bot API]
```

The CLI calls the crawl service directly. It does **not** create web check history, acquire the runner's overlap guard, or run notification scheduling. UI and scheduled checks share the runner; all three paths share the lower-level crawl service and storage model.

### 3.2 Source map

| Path | Responsibility |
| --- | --- |
| [models.py](backend/src/jobcrawler/models.py) | Search, job, saved-job contracts and validation |
| [dates.py](backend/src/jobcrawler/dates.py) | Date parsing, eligibility, ordering, update comparison, notification version |
| [crawlers/base.py](backend/src/jobcrawler/crawlers/base.py) | Interface and upstream error types |
| [crawlers/common.py](backend/src/jobcrawler/crawlers/common.py) | Shared HTTP, normalization helpers, pagination |
| [crawlers/parameters.py](backend/src/jobcrawler/crawlers/parameters.py) | Isolated defaults and recursive overrides |
| [crawlers/public_feeds.py](backend/src/jobcrawler/crawlers/public_feeds.py) | Public URL checks, matching, embedded structured data |
| [crawlers/](backend/src/jobcrawler/crawlers/) | Company mappings and reusable ATS protocols |
| [providers.py](backend/src/jobcrawler/providers.py) | Registry and display names |
| [text.py](backend/src/jobcrawler/text.py) | HTML-to-text extraction |
| [service.py](backend/src/jobcrawler/service.py) | Provider-neutral crawl orchestration and response |
| [repository.py](backend/src/jobcrawler/repository.py) | Job persistence, upserts, listing, applied marks |
| [checks.py](backend/src/jobcrawler/checks.py) | Worker, check history, cooldowns, aggregation, continuation |
| [alerts.py](backend/src/jobcrawler/alerts.py) | Profile, schedule, observations, events, digests, delivery orchestration |
| [telegram.py](backend/src/jobcrawler/telegram.py) | Fixed Telegram methods and sanitized transport errors |
| [telegram_token.py](backend/src/jobcrawler/telegram_token.py) | Environment override and local secret storage |
| [web.py](backend/src/jobcrawler/web.py) | Flask factory, routes, HTTP validation, local launcher |
| [cli.py](backend/src/jobcrawler/cli.py), [__main__.py](backend/src/jobcrawler/__main__.py) | Command-line entry points |
| [index.html](backend/src/jobcrawler/templates/index.html), [alerts.html](backend/src/jobcrawler/templates/alerts.html) | Opportunities/Applied and Alerts layouts |
| [app.js](backend/src/jobcrawler/static/app.js), [alerts.js](backend/src/jobcrawler/static/alerts.js) | Rendering, polling, preferences, actions, form state |
| [app.css](backend/src/jobcrawler/static/app.css) | Shared styling |
| [backend/tests/](backend/tests/) | Offline regression suite |
| [docs/](docs/), [research/](research/) | Usage, contracts, mappings, historical source evidence |
| [WINDOWS.md](WINDOWS.md) | Setup, migration, startup, shutdown |
| [AGENTS.md](AGENTS.md) | Repository maintenance rules |
| [start-app.bat](start-app.bat), [start-app.cmd](start-app.cmd) | Setup/start and compatibility entry point |
| [stop-app.bat](stop-app.bat), [stop-app.ps1](scripts/stop-app.ps1) | Scoped process-tree shutdown |

### 3.3 Boundary rationale

A source schema change belongs in an adapter. A shared date policy belongs in `dates.py`. Personal application state belongs in storage, not a crawler. Presentation belongs in templates and JavaScript.

This is layered architecture, but not a strict Clean Architecture implementation. The service uses a concrete repository type, and the check/alert modules own their own SQL. Those are practical choices at this size, not complete dependency inversion across every layer.

## 4. End-to-end workflows

### 4.1 Manual UI check

```mermaid
sequenceDiagram
    participant U as Browser
    participant W as Flask
    participant R as CheckRunner
    participant C as Crawl service / adapter
    participant D as SQLite
    U->>W: POST search with local action token
    W->>W: Validate company, types, limit, date
    W->>R: Start check
    R->>D: Check busy/cooldown; insert running record
    R-->>W: Check identity
    W-->>U: 202 Accepted
    R->>C: Execute in worker
    loop IDs within budget
        C->>C: Fetch, normalize, validate identity
        C->>D: Commit job snapshot
        C->>C: Classify employer dates
        C-->>R: Progress callback
        R->>D: Persist summary
    end
    R->>D: Finish status and optional continuation
    U->>W: Poll workspace
    W->>D: Read collection and history
    W-->>U: Saved jobs, counts, errors, warnings
```

The start endpoint does not hold the browser request open for the entire crawl. Reloading reads persisted work rather than initiating it again.

### 4.2 CLI

Parse arguments, merge provider defaults, construct a crawler, open storage, call `crawl()` synchronously, print normalized JSON, and close resources. `--show-params` exits before HTTP crawling or database opening. The CLI selects one registered company; `all` is a web/backend batch option.

### 4.3 Scheduled workflow

The alert thread reads saved settings, processes a finished scheduled check, recalculates yesterday in India, and asks the same runner for the selected company batch when due. A busy worker delays the attempt. Eligible events are grouped into digests, and at most one queued message is attempted per scheduler pass.

## 5. Shared contracts

### 5.1 SearchRequest

`SearchRequest` is a frozen dataclass containing `query`, `location`, `include_remote`, `max_jobs`, and optional `since_date`. Its class defaults are `Software Engineer II`, `india`, `True`, `25`, and `None`; provider/UI defaults can differ.

The UI/alert API accepts 1–200 jobs per company. The CLI requires a positive limit without that upper bound. Validation occurs in dataclass initialization, parameter helpers, and HTTP handlers. Type annotations alone do not provide runtime validation.

### 5.2 Every normalized Job field

| Field | Meaning |
| --- | --- |
| `company` | Stable lowercase company key |
| `job_id` | Provider identity as a string, including numeric IDs |
| `title` | Required nonempty source title |
| `description` | Required nonempty plain text, including available responsibilities/qualifications |
| `job_url` | Public role/application URL, checked or constructed by the adapter |
| `requisition_id` | Optional employer display number, possibly different from the source ID |
| `posted_at` | Verified posting timestamp, normalized to UTC by adapters |
| `posted_on` | Posting calendar date when a reliable timestamp is unavailable |
| `employer_updated_at` | Verified employer update timestamp |
| `employer_updated_on` | Verified employer update calendar date |
| `locations` | Source location strings; empty list when missing |
| `department` | Optional organizational unit |
| `profession`, `discipline` | Optional career classification |
| `work_site` | Specific office/work-site policy |
| `work_location` | Broad source work arrangement |
| `employment_type` | Full-time, part-time, or another source category |
| `role_type` | Source category such as individual contributor/manager |
| `travel` | Source travel requirement |
| `insight_skills`, `insight_titles` | Optional Microsoft insight names, not verified requirements |
| `fetched_at` | Local UTC snapshot-fetch time |

Optional scalars stay `None`/JSON `null`. Empty insights mean a successful empty mapping; null means disabled, unavailable, or unsuccessful. Salary is not a dedicated field, although compensation text can appear in a description.

`frozen=True` prevents field reassignment, not mutation of nested lists. The model is not deeply immutable. Posting timestamps are validated by adapter helpers; the dataclass itself explicitly validates date-only values and the employer-update timestamp. Do not describe it as validating every field uniformly.

### 5.3 Three identities

An illustrative job can have source ID `position-123`, display requisition `REQ-456`, and local database ID `42`. The first addresses the source API, the second is an employer reference, and the third is the stable foreign-key target.

The business identity is `(company, job_id)`. Two companies may use the same source ID without referring to the same job.

### 5.4 SavedJob and CrawlResult

`SavedJob` adds a local ID and internal `is_new` / `is_employer_updated` flags. Its JSON conversion adds `id` to the normalized fields; the internal flags do not change existing common field meanings. Web checks expose discovery/update metadata separately.

`CrawlResult` schema `1.1` contains:

| Property | Meaning |
| --- | --- |
| `company`, `status` | Provider and complete/partial/failed outcome |
| `jobs` | Matching saved snapshots, or all saves without a cutoff |
| `undated_jobs` | Saved snapshots without usable employer dates when filtering |
| `errors` | Search/details stage, source ID if applicable, message |
| `warnings` | Nonfatal source/coverage issues |
| `counts` | Checked, saved, matched, undated, older, future |
| `scan_limit_reached` | Attempt or candidate cap reached |
| `scan_progress` | Small provider coverage summary, currently Meta |

The service internally retains all saved jobs as well as the filtered result. Full examples are [response.example.json](docs/response.example.json) and [check.example.json](docs/check.example.json). Web check responses additionally contain history, timing, discovery, and batch context; they are not the same envelope as CLI output.

### 5.5 Description cleanup

`html_to_text()` decodes HTML character references, adds breaks around common block tags, ignores script/style contents, normalizes whitespace, and removes empty lines. It intentionally loses rich formatting and embedded media. Supporting rich HTML later would require a separate sanitization/rendering policy.

## 6. Patterns and design principles

### 6.1 Patterns tied to actual code

| Pattern or technique | Where and why |
| --- | --- |
| Strategy | The service accepts interchangeable `JobCrawler` implementations |
| Adapter | Source response fields become the shared `Job` model |
| Repository | `JobRepository` encapsulates job SQL and transactions |
| Service layer | `crawl()` coordinates fetching, storage, filtering, limits, and failures |
| Registry / factory-style lookup | `CRAWLERS[company]` selects a constructor |
| Shared protocol templates | Workday, Oracle Recruiting, and Greenhouse algorithms are configured by company subclasses |
| Dependency injection | Fake sessions, providers, Telegram transport, token store, and clock support testing |
| Iterator/generator | `search()` yields IDs so the consumer can stop at a budget |
| Context manager | `with` closes owned sessions and database connections |
| Durable outbox | Events and pending messages persist before external delivery |
| Explicit state machine | Check/delivery statuses encode transitions using SQL and ordinary conditionals |
| Progress callback | Service reports progress without depending on Flask or the UI |

The registry is not an elaborate Abstract Factory or dynamic plugin loader. The callback is not a general event bus. The outbox is not full event sourcing. A timed provider cooldown is not a complete closed/open/half-open circuit breaker.

### 6.2 Interface and substitutability

The conceptual contract is:

```python
class JobCrawler(ABC):
    @abstractmethod
    def search(self, request: SearchRequest) -> Iterator[str]:
        ...

    @abstractmethod
    def fetch_job(self, job_id: str, *, location: str = "") -> Job:
        ...
```

Adapters also expose a stable `company`, resource cleanup, configuration, and optional capabilities. A provider must return the requested identity and a valid normalized job, not arbitrary source dictionaries. The service checks identity because abstract methods cannot enforce semantic correctness.

Complete-feed providers may cache data and satisfy detail retrieval without another HTTP request. A generator interface does not imply constant memory or streaming at every underlying source.

### 6.3 Ownership and injection

A crawler closes the session it created. It leaves an injected session to its caller. The app factory can inject provider/Telegram/token dependencies, and `AlertManager` can inject a clock. No dependency-injection framework is needed for these explicit seams.

Repository abstraction applies to job persistence. Checks and alerts execute their own workflow SQL, so the project does not have a repository interface for every table.

### 6.4 SOLID and practical principles

| Principle | Application | Qualification |
| --- | --- | --- |
| Single responsibility | Separate source mapping, policy, storage, routes, transport | AlertManager still coordinates several related concerns |
| Open/closed | New companies reuse the pipeline | Registry edits and new capabilities can still require shared changes |
| Liskov substitution | Common identity and normalized response semantics | Contract tests and runtime checks enforce behavior beyond method signatures |
| Interface segregation | Small crawler core; optional remote/insight/state capabilities | Unsupported options are rejected explicitly |
| Dependency inversion | Orchestration targets the crawler abstraction; collaborators are injectable | Persistence still uses concrete SQLite-oriented code |
| DRY | Shared date rules, ATS families, helpers, service loop | Microsoft's separate transport is a consolidation opportunity |
| KISS | SQLite, one worker, plain JS, few dependencies | Simplicity comes with a scale/process ceiling |
| YAGNI | No broker, ORM, frontend framework, or apply bot without a need | Add infrastructure when a concrete requirement justifies it |

Design principles guide useful boundaries; they do not require more classes regardless of benefit. The app is a practical layered monolith, not microservices, distributed CQRS, or a Singleton-based framework.

## 7. Database and transactions

### 7.1 Relationships

```mermaid
erDiagram
    jobs ||--|| job_details : current_snapshot
    jobs ||--o| job_state : personal_state
    jobs ||--o| alert_seen : observation
    jobs ||--o{ alert_events : versions
    alert_deliveries o|--o{ alert_events : groups
    checks o|--o{ checks : parent_batch
    jobs {
        integer id PK
        text company
        text job_id
        text first_seen_at
        text last_seen_at
    }
    job_details {
        integer job_record_id PK,FK
        text title
        text description
        text posted_at
        text employer_updated_at
    }
    job_state {
        integer job_record_id PK,FK
        text applied_at
        text content_updated_at
    }
    alert_events {
        integer id PK
        integer job_record_id FK
        text version
        integer delivery_id FK
        text status
    }
    alert_deliveries {
        integer id PK
        text status
        integer attempts
        integer telegram_message_id
    }
```

The diagram abbreviates columns. Settings and continuation are additional tables without enforced relationships in this diagram.

### 7.2 All nine tables

| Table | Important columns and constraints | Role |
| --- | --- | --- |
| `jobs` | Integer ID; unique company/source ID; first/last seen | Stable identity |
| `job_details` | Local job primary/foreign key; remaining normalized fields | One current snapshot |
| `job_state` | Local job primary/foreign key; applied and content-update times | User state and local changes |
| `checks` | UUID ID, company, request JSON, status, start/finish, summary JSON, parent ID | Progress and historical outcomes |
| `crawler_search_state` | Composite company/search-key primary key; state JSON, updated time | Provider-owned continuation |
| `alert_settings` | Singleton `id=1`; config JSON, enabled, revision, initialized, next run, current check/revision, last check/status/success/error, Telegram retry time | Profile and schedule |
| `alert_seen` | Local job primary/foreign key; employer update timestamp/date | Durable observation baseline |
| `alert_events` | ID, local job, version, reason, revision, queued time, status, delivery ID; unique local job/version | Logical event ledger |
| `alert_deliveries` | ID, revision, chat, kind, status, body, attempts, due time, error, receipt, created/sent times | Digest/test outbox |

Identity and description are separate because their lifecycles differ and because personal/notification records require stable references. Lists and workflow summaries use JSON text for simplicity; this is not a claim of full relational normalization.

### 7.3 Exact save sequence

Within one transaction, `JobRepository.save()`:

1. Converts fields to storage values and serializes list columns.
2. Inserts the identity with `ON CONFLICT(company, job_id) DO NOTHING`.
3. Uses insertion row count to determine `is_new`.
4. Updates only `last_seen_at` for an existing identity.
5. Reads the stable local ID and previous content fields.
6. Compares core content and employer updates.
7. Inserts/updates the current details on the local key.
8. Changes `content_updated_at` only if core content changed.
9. Commits and returns a `SavedJob`.

A failed details write rolls back that job's identity insert/update too. Earlier jobs from the crawl remain committed: the transaction scope is one job, not an entire source scan.

SQLite's conflict-specific UPSERT supports this behavior. Identity rows are not replaced, preserving their references and first-seen meaning. [SQLite UPSERT documentation](https://www.sqlite.org/lang_upsert.html).

### 7.4 Content changes and snapshots

Core content comparison excludes `fetched_at`, `insight_skills`, and `insight_titles`. Identical crawls and insight-only differences do not bump “Updated here.” Changed descriptions, titles, dates, or location representation can.

This is direct field comparison, not a hash or semantic diff; list ordering can count as a change. Successful snapshots can replace missing optional values with null. Failed detail requests leave the previous snapshot untouched. There is no full description-version history.

### 7.5 Connections, SQL safety, and migrations

Connections use a 30-second SQLite lock timeout. User values are bound parameters. Sort expressions are allowlisted, and generated detail column names come from the dataclass, not user input.

Repository/alert connections enable foreign keys. The check runner declares its parent relation but does not enable foreign keys in its own connection helper; consistent enforcement is a potential improvement. Connections are opened in the threads/operations using them, rather than sharing one global connection. WAL mode is not configured.

Startup creates missing tables, inspects existing columns with `PRAGMA table_info`, and adds missing date/parent columns. Older check JSON receives defaults on decode. Existing identities, applied marks, and history remain intact. Missing employer dates populate during later crawls.

There is no migration framework or schema-version ledger. Explicit numbered migrations would help as schema changes become more complex.

### 7.6 Transaction boundaries and crashes

Snapshots, check summaries, scan continuation, event capture, and delivery receipts have separate commits. Continuation is saved only after crawl persistence succeeds. Observation/event updates commit together. A delivery commits `sending` before its external HTTP call.

A crash between a snapshot and its progress reference can require a later crawl before alert observation catches up. The application must not be described as an atomic transaction spanning source ingestion, all progress metadata, and Telegram.

## 8. Employer dates and sorting

### 8.1 Precision and meaning

An instant such as `2026-09-20T18:30:00Z` has a known timezone and time. A date such as `2026-09-21` does not. The app preserves them in separate `*_at` and `*_on` fields rather than inventing midnight UTC.

Local `fetched_at`, first/last seen, and content-update time never establish employer recency.

### 8.2 Shared classification

```text
validate the real YYYY-MM-DD cutoff
parse available employer posting and update values
no usable values -> undated
exclude future values from current eligibility
any current value with India/source day >= cutoff -> matching
otherwise any current value exists -> older
otherwise -> future
```

Posting and update qualify independently. A recent posting can qualify despite a future update; a recent update can qualify despite an old posting.

No cutoff preserves unfiltered behavior: `classify()` returns matching, including for undated/future jobs. Scheduled alerts always supply a cutoff, so that unfiltered exception does not apply to alerts.

### 8.3 Examples

Assume cutoff Sep 21 and today Sep 22, 2026, in India:

| Posted | Employer updated | Classification |
| --- | --- | --- |
| Sep 20 | Unknown | Older |
| Sep 21 | Unknown | Matching, inclusive |
| Sep 22 | Unknown | Matching |
| Aug 10 | Sep 22 | Matching through update |
| Unknown | Sep 21 | Matching through update |
| Unknown | Unknown | Undated |
| Sep 23 | Unknown | Future |
| Sep 22 | Sep 23 | Matching through posting |
| Aug 10 | Sep 23 | Older; the only current value is old |

A timestamp later today remains future until its instant arrives. A calendar date equal to today is eligible because the source provides no finer precision.

### 8.4 India time and update comparison

`dates.INDIA` uses a named fixed UTC+05:30 offset, avoiding a separate timezone database for this contemporary India requirement. It is not a generic historical/DST timezone implementation; a broader timezone product should use a timezone database.

For a Sep 21 cutoff, Sep 20 at 18:29:59 UTC is just before India midnight and fails; 18:30:00 UTC is exactly midnight and qualifies. `yesterday()` converts now to India, takes the date, and subtracts one day. It is recomputed each automated run, including across month/year boundaries, rather than treated as a rolling 24 hours.

Two timestamp updates compare instants. If either is date-only, comparison uses calendar days. Date-only sources cannot identify two updates on the same day. A newly available update can advance an unknown baseline; missing values cannot advance it.

### 8.5 Save, filter, and sort

The service saves valid snapshots before classification. Older/undated/future values are retained. One comparison time is captured for a crawl; browsing re-evaluates against a current response time. Historical counts retain the check's original context.

The crawler never stops just because a posting is old: later entries may have recent updates. Employer activity sorting uses the latest usable nonfuture posting/update. Date-only values use the start of their India day only as an ordering convention; that invented sort instant is never stored. Unknown dates sort last. Local-update and new-first sorts have separate meanings.

## 9. HTTP and pagination

### 9.1 Sessions, timeouts, and pacing

Crawlers reuse `requests.Session` and send minimal application headers. They do not require the original script's personal cookies, CSRF tokens, or telemetry headers. Sessions are owned by the adapter unless injected by the caller.

Most sources default to a 30-second Requests timeout; Walmart uses 45. This is not a whole-crawl wall-clock deadline. Retry delays, `Retry-After`, many pages, and slow responses increase elapsed time. Typical explicit request spacing is 0.25 seconds; Meta uses 0.5 seconds.

This pacing is not a token-bucket rate limiter. Provider limits may differ, and a bounded job count does not guarantee a bounded total completion time.

### 9.2 Transport retries versus future checks

The provider transport allows up to three retries with a 0.5 backoff factor for 429, 500, 502, 503, and 504. Respecting `Retry-After` can extend waiting. `raise_on_status=False` preserves the final response so the application can report a useful typed failure rather than only a generic retry exception.

The common adapter retries GET and the **read-only** search/detail POSTs used by these providers. That policy would not automatically be appropriate for submitting applications or another side-effecting POST.

After request-level retries, a typed retryable error can stop this provider and persist a cooldown for a later check. These are two separate mechanisms: retrying an HTTP call now, and refusing another provider check until later.

### 9.3 Error taxonomy

| Failure | Behavior |
| --- | --- |
| Invalid JSON, malformed shape, wrong identity | Explicit `CrawlerError` |
| Final HTTP 429 | `RateLimitError`, a subtype of `RetryableCrawlerError` |
| Final 503 through common HttpCrawler | Retryable error and cooldown |
| Other unsuccessful HTTP response | Explicit source failure |
| Missing required description/title | Reject, rather than fabricate required text |
| Optional Microsoft insight failure | Preserve valid job with null insights and log a warning |
| SQLite error | Abort local persistence workflow; do not mislabel as an employer outage |

Microsoft retains its own transport: its final cooldown translation explicitly covers 429, but not the common transport's final-503 behavior. After transport retries, Microsoft 503 remains an ordinary crawler error. Optional insight failures are swallowed as supplemental failures, even when their underlying error is typed as rate limiting. Unifying these differences is an improvement option, not existing behavior.

Where supported, `Retry-After` is parsed as seconds or an HTTP date; missing/unusable values default to 60 seconds. Check history preserves the cooldown across restart. The runner consults recent company history, not an independent distributed rate-limit store.

### 9.4 Pagination correctness

Offset sources advance by actual records returned. Page-number sources increment the page and use configured/verified page size. IDs are deduplicated in adapters and defensively in the service.

An empty successful initial result is valid when consistent with the count. A repeating page, malformed count, unexpected early end, or page guard exhaustion is normally an explicit failure. Oracle alone permits its verified reported-total mismatch after valid listings, recording a warning; other Oracle tenants remain strict.

### 9.5 Separate budgets

- `max_jobs` caps unique yielded IDs attempted, including detail failures and date-excluded saves.
- `max_pages` caps search pages and reports incomplete pagination when exhausted.
- Meta's `max_scan_jobs` caps candidate pages examined before title/location matching.

None is a universal HTTP request cap. Workday probes facets, complete feeds load larger collections, and retries/insights add calls. A run can be complete and still report limited coverage.

## 10. All 20 crawlers

### 10.1 Mapping overview

The table describes fields the code verifies and maps. “Unknown” means null, not a fallback to local discovery time.

| Company / key | Adapter and protocol | Employer posting | Employer update |
| --- | --- | --- | --- |
| Microsoft / `microsoft` | [microsoft.py](backend/src/jobcrawler/crawlers/microsoft.py), public PCS endpoints | `postedTs` timestamp | Unknown |
| Oracle / `oracle` | [oracle.py](backend/src/jobcrawler/crawlers/oracle.py), Oracle Recruiting | `ExternalPostedStartDate` | Unknown |
| Amazon / `amazon` | [amazon.py](backend/src/jobcrawler/crawlers/amazon.py), Jobs JSON | `posted_date` calendar date | Unknown |
| JPMorgan / `jpmorgan` | [jpmorgan.py](backend/src/jobcrawler/crawlers/jpmorgan.py), Oracle Recruiting | `ExternalPostedStartDate` | Unknown |
| Goldman Sachs / `goldman_sachs` | [goldman_sachs.py](backend/src/jobcrawler/crawlers/goldman_sachs.py), GraphQL and restricted fallback | Only fallback `ExternalPostedStartDate` | Unknown |
| American Express / `amex` | [amex.py](backend/src/jobcrawler/crawlers/amex.py), Oracle Recruiting | `ExternalPostedStartDate` | Unknown |
| Walmart / `walmart` | [walmart.py](backend/src/jobcrawler/crawlers/walmart.py), persisted GraphQL queries | `jobPostingStartDate` | Unknown |
| Visa / `visa` | [visa.py](backend/src/jobcrawler/crawlers/visa.py), Workday | `startDate` calendar date | Unknown |
| Adobe / `adobe` | [adobe.py](backend/src/jobcrawler/crawlers/adobe.py), Workday | `startDate` calendar date | Unknown |
| Atlassian / `atlassian` | [atlassian.py](backend/src/jobcrawler/crawlers/atlassian.py), complete feed | Unknown | `portalJobPost.updatedDate` calendar date |
| Uber / `uber` | [uber.py](backend/src/jobcrawler/crawlers/uber.py), Oracle Recruiting | `ExternalPostedStartDate` | Unknown |
| ServiceNow / `servicenow` | [servicenow.py](backend/src/jobcrawler/crawlers/servicenow.py), SmartRecruiters | `releasedDate` | Unknown |
| Meta / `meta` | [meta.py](backend/src/jobcrawler/crawlers/meta.py), sitemap/JSON-LD | `datePosted` | Unknown |
| Wells Fargo / `wells_fargo` | [wells_fargo.py](backend/src/jobcrawler/crawlers/wells_fargo.py), Workday | `startDate` calendar date | Unknown |
| Rippling / `rippling` | [rippling.py](backend/src/jobcrawler/crawlers/rippling.py), public search and ATS pages | Unknown | Unknown |
| Mastercard / `mastercard` | [mastercard.py](backend/src/jobcrawler/crawlers/mastercard.py), Workday | `startDate` calendar date | Unknown |
| Netflix / `netflix` | [netflix.py](backend/src/jobcrawler/crawlers/netflix.py), Eightfold apply/v2 | Unknown | Unknown |
| eBay / `ebay` | [ebay.py](backend/src/jobcrawler/crawlers/ebay.py), Workday | `startDate` calendar date | Unknown |
| Stripe / `stripe` | [stripe.py](backend/src/jobcrawler/crawlers/stripe.py), Greenhouse | `first_published` | `updated_at` |
| Airbnb / `airbnb` | [airbnb.py](backend/src/jobcrawler/crawlers/airbnb.py), Greenhouse | `first_published` | `updated_at` |

### 10.2 Microsoft

Search yields position IDs from `data.positions`. Offset advances by actual received records. Details use `position_id` and must return the same `id`. Display requisition uses `displayJobId` or `atsJobId`, which is intentionally separate from the lookup identity.

`name`, `jobDescription`, and `postedTs` become title, cleaned description, and UTC posting timestamp. Locations, classification, employment/role type, travel, specific work-site policy, and broad work arrangement remain distinct fields.

Optional `position_insights` adds skill/title names; it is off by default and failure does not discard core details. It is supplemental information, not a verified list of job requirements. Only Microsoft implements the common remote-exclusion capability.

### 10.3 Oracle Recruiting family

[oracle_recruiting.py](backend/src/jobcrawler/crawlers/oracle_recruiting.py) serves Oracle, JPMorgan, Amex, and Uber. Company modules supply independent defaults, tenant endpoints, site identifiers, and public URL bases.

Search uses finder expressions with offset pagination. Exact detail lookup requests required expansions and checks identity. Description combines external description, responsibilities, and qualifications; locations combine primary and secondary names.

Finder strings have their own delimiters beyond URL encoding. Commas, semicolons, and quotes in values are rejected. Verified source location IDs can address compound location cases. Tenant IDs cannot be assumed interchangeable.

Oracle's known overcount exception is deliberately scoped to Oracle. Empty initial results with a positive total, repeated pages, and HTTP failures remain errors.

### 10.4 Amazon

The same public JSON endpoint supports search and exact requisition lookup. The source identity is `id_icims`. Common locations map configured country names or ISO3 codes to `normalized_country_code[]`.

An arbitrary city name is rejected instead of silently becoming a global search. Native city experiments require blank common location plus a verified native parameter. Location data can contain nested JSON strings, which are parsed and validated.

The description retains basic/preferred qualification sections. Posting date remains date-only. Public job URLs are restricted to Amazon Jobs hosts, and work arrangement is mapped only when the source value supports it.

### 10.5 Goldman Sachs

Explicit GraphQL operations retrieve paginated source identities and detailed roles. Location becomes a source filter. Details must match `externalSource.sourceId`, remain posted, and permit applying where that flag is supplied.

If GraphQL has no readable description, the adapter accepts only its verified Goldman Oracle host, site, and exact matching job path. It then calls a fixed requisition endpoint and validates the returned ID. Unsupported links, wrong records, and empty fallback descriptions remain failures.

The current posting timestamp is populated only through that fallback path. A normal GraphQL role with a description can still be undated. This is intentionally more conservative than guessing from internal records.

### 10.6 Walmart

Configured persisted-query IDs address the website's search and details operations. Search returns tool artifacts; the crawler accepts only successful current-job results, validates page number and the verified page size of ten, and carries refined query/filter context between pages.

Future roles, content results, and generated narrative are not vacancies. Detail identity and open status are checked, and missing combined description can be assembled from available sections. Query IDs can change with the website. India coverage remains unverified in the project evidence.

### 10.7 Workday family

[workday.py](backend/src/jobcrawler/crawlers/workday.py) serves Visa, Adobe, Wells Fargo, Mastercard, and eBay. Read-only CXS search POSTs use tenant-specific host/site configuration.

A location search first resolves real country/location facets from that tenant's response. The crawler does not hardcode another employer's country UUID. Requisition numbers in listings map to validated external detail paths. Details must match `jobReqId` and remain posted/applicable.

`startDate` becomes a calendar date. Relative labels such as “posted two days ago” are not converted into invented UTC instants. Standalone detail lookup can first search the requisition number to discover its path.

### 10.8 Greenhouse family

[greenhouse.py](backend/src/jobcrawler/crawlers/greenhouse.py) serves Stripe and Airbnb. It loads the public board, validates the reported total, skips prospect/community entries lacking an internal job reference, and applies local case-insensitive title/location substring matching.

The public post ID is the job identity; `internal_job_id` is not substituted for it. Configured city aliases help match India where the source publishes city-only text; these are explicit string rules, not geocoding.

Details map posting and update timestamps separately, decode description content, and restrict public URLs to known hosts.

### 10.9 Atlassian

The full feed contains details, so it is cached within the crawler instance and reused after local title/location filtering. Description combines overview, responsibilities, qualifications, and compensation.

The update string has a date/time without a verified timezone. The adapter preserves its calendar date instead of presenting an unsupported timestamp precision.

### 10.10 ServiceNow

SmartRecruiters search uses offsets and native country filters from configured names or ISO2 codes. City filtering is a separate native option. Details combine company description, role description, qualifications, and additional information.

`releasedDate` supplies the posting instant. Explicit remote/hybrid flags inform arrangement; missing flags are not automatically guessed as onsite.

### 10.11 Rippling

The crawler reads public page bootstrap data, discovers the current careers index and browser search-only configuration, and keeps that configuration in memory. It does not require a personal account token or private administrative credentials.

Location facets drive filtering. Algolia `jobId` identifies a posting; `objectID` may identify a job/location pair and would introduce duplicates if used incorrectly. Details parse structured ATS page data, validate the UUID, and reject unlisted/mismatched jobs.

Internal record timestamps remain unused for employer recency. The bootstrap parser depends on website script structure and fails explicitly if that structure changes.

### 10.12 Netflix

Netflix uses Eightfold apply/v2, not Microsoft's PCS response shape. Search is offset-based; details check identity and reject private positions. Current mappings do not establish verified employer dates.

### 10.13 Meta

Meta uses a fixed public sitemap plus structured `JobPosting` JSON-LD from detail pages. It validates allowed URLs, canonical page identity, and expiration data. Responsibilities and qualifications remain part of the plain description.

Sitemap modification times do not establish employer updates. Detail pages must be inspected to filter keywords/location, requiring the separate scan budget and continuation below.

## 11. Meta continuation

Repeatedly inspecting only the first 50 sitemap jobs would never progress into the rest of the source. Meta therefore exposes provider-owned state persisted by the runner:

```json
{"version": 1, "known_ids": ["100", "101", "102"], "remaining_ids": ["102"]}
```

These are illustrative IDs. The key is company plus a SHA-256 hash of canonical JSON search criteria: normalized query/location, remote inclusion, and native parameters. Date cutoff and runtime budgets are excluded, so a new day or changed job limit does not restart progress. Different searches remain isolated. Hashing here is a deterministic key, not encryption.

### 11.1 Resume steps

1. Load and deduplicate the current sitemap.
2. Identify newly appearing IDs.
3. Remove vanished IDs from the previous remaining queue.
4. Prioritize new IDs, then continue remaining candidates.
5. Start another full pass once the prior pass has finished.
6. Inspect up to the candidate budget and cache fetched details.
7. Advance in-memory state before yielding a matching ID, because the service can stop the generator at its job cap.
8. Persist continuation only after crawl persistence returns successfully.

Retryable source errors leave the current candidate pending. A nonretryable bad/stale page advances past it while reporting a failure, so one invalid job cannot block every later scan. A subsequent full pass can revisit it.

### 11.2 Coverage and consistency

`scan_progress.examined` measures candidate pages; `counts.checked` measures matching IDs attempted by the shared service. Zero matching IDs after 50 candidates does not mean no jobs exist.

Budget exhaustion records a coverage warning rather than a provider error. Database failure prevents durable continuation advancement. Because state contains sitemap-sized ID lists, memory/storage is proportional to sitemap size; a dedicated candidate table is a possible larger-scale alternative.

## 12. Discovery and applied jobs

### 12.1 Three separate meanings

| Meaning | Source of truth |
| --- | --- |
| Newly discovered locally | First successful identity insert |
| Updated here | Changed normalized core content |
| Updated by employer | Verified source update timestamp/date |

A job discovered today may have been posted months ago. A description can change locally without a verified employer update. These are not interchangeable events.

### 12.2 UI flags and history

Check summaries persist company-qualified new/saved identities. The UI marks membership using each company's latest check. “New in latest checks” is not a permanent unread flag.

Applied jobs disappear from available/new opportunity counts. Historical check summaries describe their original runs; they do not rewrite themselves whenever the user applies later.

### 12.3 Application state

Marking applied sets `job_state.applied_at`. Repeating the action preserves its original time; undo clears it. Detail refresh cannot overwrite it. The Applied page ignores the Opportunities cutoff so older applications remain accessible.

The button only tracks the user's action locally. It does not submit an employer application. Opening the external role link does not automatically mark the job applied.

### 12.4 Source regressions

A successful snapshot can lose an optional date or insight field. A failed detail call preserves previous details. The notification observation baseline is deliberately separate so a missing/regressed update in the newest snapshot does not erase deduplication history.

## 13. Checks and concurrency

### 13.1 Worker ownership

`CheckRunner` owns `ThreadPoolExecutor(max_workers=1)` and a lock around starting work. It consults persisted active checks before submitting another. The single worker limits execution, while the active-check guard prevents a backlog of overlapping requests from being queued.

Flask can serve browsing requests concurrently in request threads. SQLite connections are local to their operations. This does not make multiple app processes safe: they have separate locks and recovery logic. One app process per database is an operational requirement.

### 13.2 All-company batches

A parent check represents the batch; sequential children represent providers. The parent reports current company, completed/total companies, aggregated counts, and per-company outcomes. Cooldown skips only that source, leaving other providers to continue.

Limits are per company. Twenty companies at 25 IDs can attempt up to 500 yielded IDs, plus candidate/probe/retry requests. Search work is not parallelized across providers in the current code.

### 13.3 Status meanings

| Status | Meaning |
| --- | --- |
| `running` | Registered work in progress |
| `complete` | Configured bounded run finished without search/detail errors |
| `partial` | Errors occurred but usable work was retained |
| `failed` | Errors prevented useful saved results for a single-company run |
| `interrupted` | Previous process stopped before finishing a registered run |

For a single source, saved snapshots include date-excluded records when deciding partial versus failed. For a batch, a completed child can also support a partial outcome even if no jobs were saved. Warnings alone do not imply failure, and zero matches after valid filtering is not an error.

### 13.4 History, progress, and restart

The service invokes a progress callback after each job attempt; the runner persists a summary. The UI polls it. This trades repeated writes/reads for simple reload recovery without persistent browser connections.

Startup marks leftover running checks interrupted. It preserves saved data and historical errors. History APIs show the latest 20 relevant checks, but older records are not automatically purged. Cooldowns are found in recent company history.

A second process is especially unsafe because its startup can mark another process's running work interrupted. The port probe prevents common duplicate starts on one port, but it is not a cross-process database lease.

## 14. UI and local API

### 14.1 Pages and state

`/` serves Opportunities, `/applied` serves applied jobs, and `/alerts` serves saved search and Telegram configuration. Server-rendered HTML provides layout and a local action token; plain JavaScript fetches current data.

`localStorage` keeps browser conveniences: last submitted manual search, cutoff, and page sort. SQLite stores the authoritative alert profile and business data. A database transfer does not transfer browser preferences.

Changing the date immediately refreshes saved listings and uses that value for the next check. Clearing it restores unfiltered browsing. Company changes load provider defaults while keeping the shared cutoff preference.

### 14.2 Polling and response races

Opportunities refreshes every 1.5 seconds while checking, every 30 seconds when idle, and after four seconds on an active-check fetch error. Hidden tabs defer workspace work; returning refreshes it.

An increasing request counter discards older responses after a newer refresh. Details use a separate counter so a slow response cannot replace a different open job. Buttons guard duplicate actions and show provider cooldowns.

Alerts refreshes every five seconds. A dirty-form flag keeps background status from overwriting unsaved edits. Test/check buttons require saved settings where appropriate, and the token field stays blank after saving.

### 14.3 API surface

| Method/path | Purpose |
| --- | --- |
| `GET /api/companies` | Registry entries, defaults, capability flags |
| `GET /api/workspace` | Saved collection, undated section, counts, history, active/latest checks |
| `GET /api/jobs/<company>/<job_id>` | Full saved description and local metadata |
| `POST /api/jobs/<company>/<job_id>/applied` | Mark/undo applied |
| `POST /api/checks` | Start validated background work; returns 202 |
| `GET /api/checks/<check_id>` | Read persisted progress |
| `GET /api/alerts` | Saved profile, next attempt, worker/check status, recent deliveries |
| `POST /api/alerts` | Save criteria, destination, switches, optional token |
| `POST /api/alerts/check` | Request immediate enabled-profile check |
| `POST /api/alerts/test` | Queue a connection test |
| `POST /api/alerts/telegram/chats` | Discover private chat choices |
| `POST /api/alerts/deliveries/<id>/retry` | Retry failed/uncertain current-profile delivery |

Typical failures return 400 for invalid values, 403 for missing/stale local token, 404 for missing resources, 409 for overlapping checks, 429 for provider cooldown, and 500 for database errors.

### 14.4 Browse versus crawl

Workspace reads, sorting, tab switches, saved detail requests, and browser reloads use local data. They do not query employers. The quick text filter searches displayed company/title/location/work-site text; it is separate from provider keyword search.

Source search semantics are not uniform. Several sources use native matching; complete-feed adapters use case-insensitive substring matching. The system is not a cross-company semantic search engine.

### 14.5 Rendering

Job rows/descriptions use DOM creation and `textContent`. Alert templates escape dynamic values before inserting HTML. Apply links accept HTTP/HTTPS schemes. Dates label employer posting, employer update, and local update separately.

Labels, buttons, selected-tab attributes, and a native dialog provide accessibility foundations. No formal accessibility audit is claimed.

## 15. Automated scheduling

### 15.1 Saved profile

The backend saves one profile: companies, query, location, limit, new/update switches, numeric chat ID, and enabled state. It also records due/current/last check state, failures, and Telegram cooldown. The bot token is stored elsewhere.

One-off Opportunities searches are independent. Editing a manual search does not silently change what notifications search for.

### 15.2 Timing and lifecycle

`INTERVAL_SECONDS=600`. The alert thread calls `tick()` and waits five seconds on a stop event. A successful start sets the next due attempt to that start plus 600 seconds. A long check or busy manual worker postpones later attempts; missed intervals are not replayed in a burst.

The scheduler is best-effort. Ten minutes is an attempt interval, not a maximum crawl duration or guaranteed notification latency. Closing the browser does not stop it; sleeping the machine or stopping Python does.

The standard launcher uses `create_app(..., start_scheduler=True)`. The factory default is false to keep tests and embedding from unexpectedly starting automation.

### 15.3 Pause and settings revisions

First enable or changed enabled criteria makes a run due immediately. Pausing blocks new scheduled work and digest sends. An existing check can finish and retain observations; explicit connection tests can send while paused.

Changing profile fields increments a revision and cancels pending events and unsent/retryable old-profile deliveries. Running work records the revision it started with, preventing the old search from notifying under a new configuration. Sent event keys and observation baselines survive changes and pauses.

## 16. Notification eligibility

### 16.1 Why first-insert flags are insufficient

`SavedJob.is_new` lasts only for that save. A manual/CLI run may insert a job before the scheduled search sees it. A known job may acquire an employer update. Restarting must not erase notification decisions.

Alerts therefore use durable observations and a versioned event ledger, separate from UI discovery flags.

### 16.2 First-enable baseline

At first enable, all existing saved identities and known employer updates are recorded in `alert_seen`. Existing data becomes the baseline instead of a large initial notification backlog.

A later identity can qualify when the saved search encounters it, including one first inserted by a later manual/CLI crawl. UI “new” still means first database insertion; alert “new” means absent from the alert observation baseline.

### 16.3 Capture algorithm

For each saved identity in the scheduled check:

1. Reload job and applied state; confirm the company belongs to the saved selection.
2. Read the previous observation.
3. No observation means a potential `new` event.
4. Otherwise a nonfuture advanced employer update means a potential `updated` event.
5. Insert/advance the observation without lowering its employer-update baseline.
6. Require shared date eligibility and unapplied state.
7. For an update event, require the update itself to meet the cutoff.
8. Check the new/update notification switch.
9. Insert the unique event version if absent.

Observation advances even for ineligible jobs. A previously seen undated role does not become a new discovery solely because a posting date appears later. A newly available employer-update field can still qualify as an update under the rules.

### 16.4 Version and uniqueness

The logical key is `(company, job_id, employer_update_version)`. Without a current usable employer update, the version is `published`. Timestamp versions normalize to UTC, so equivalent offsets produce the same key.

SQLite enforces `UNIQUE(job_record_id, version)` because the local job key already resolves company/source identity. Date-only versions cannot distinguish multiple changes on the same day.

| Repeated observation | Outcome |
| --- | --- |
| Existing job before first enable | Baseline only |
| New eligible identity afterward | One new event |
| Same job and employer version | No additional event |
| Local description change only | No employer-update event |
| Employer update advances recently | One update event |
| Update disappears or regresses | Baseline does not move backward |
| Previously sent update returns | Unique version prevents repetition |
| Job is applied before delivery retry | Cancel during revalidation |

Baseline/event changes commit together for the capture operation. They are independent of replaceable detail snapshots.

### 16.5 Revalidation and its limit

Before sending, the worker reloads current data and checks application state, current date window, event version, and settings revision. Update events must still have recent updates. Applied, expired-window, superseded, or old-profile events are cancelled.

There is still a small external-operation race: if the user marks applied after that final check during an already-started send, the message may arrive. The app does not have a distributed transaction spanning a UI action and Telegram.

## 17. Telegram delivery

### 17.1 Transport

`TelegramClient` uses fixed Bot API methods with sanitized errors, 10/20-second connect/read timeouts, and redirects disabled. Messages are plain text with previews disabled. Success must include an integer message receipt.

Chat discovery reads private chat metadata from `getUpdates` without advancing an offset. It does not consume updates through an acknowledgement offset or change webhooks. Manual numeric chat ID entry is available when discovery is unsuitable.

### 17.2 Digest construction

A digest contains search/window context, company, title, employer dates, and application link. It excludes full descriptions and application credentials. The code uses an internal budget of **3,800 UTF-16 units**, truncates long titles, and replaces invalid/overlong links with a suggestion to view the app. It can repack messages if details grow before retry.

Telegram documents a 4,096-character `sendMessage` text limit and returns a sent message on success. Its method does not expose a general idempotency-key parameter, which is relevant to ambiguous delivery. [Telegram sendMessage reference](https://core.telegram.org/bots/api#sendmessage).

### 17.3 Persisted delivery states

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> sending: eligible and due
    retry --> sending: retry due
    sending --> sent: confirmed receipt
    sending --> retry: known transient failure
    sending --> failed: permanent failure or attempt cap
    sending --> uncertain: outcome unknown
    pending --> cancelled: no eligible jobs or settings changed
    retry --> cancelled: no eligible jobs or settings changed
    failed --> retry: explicit retry
    uncertain --> retry: explicit retry accepting duplicate risk
```

A configuration change can also cancel failed/uncertain old-profile deliveries. This state machine is implemented with SQL columns and conditionals, not a separate framework.

### 17.4 Retry policy

Known transient failures can retry up to five total attempts, normally waiting 60, 120, 240, and 480 seconds before subsequent attempts. Telegram's `retry_after` can extend the delay and block other sends through a shared app cooldown.

Invalid tokens, blocked bots, wrong chats, and exhausted attempts require correction/manual retry. Every attempt and error is persisted. Only one message is attempted per scheduler pass; sending is separate from provider crawling.

### 17.5 Uncertain delivery and exactly-once limits

A lost response can occur after Telegram accepted a message. Repeating it automatically can duplicate it; claiming confirmed success would also be unjustified.

The app commits `sending` before the call. Unknown transport outcomes become `uncertain`. Startup converts leftover `sending` records to uncertain too. Automatic retries stop, and the user must check the chat before explicit retry accepting duplicate risk.

The guarantee is durable logical deduplication and no automatic replay of acknowledged deliveries, not exactly-once delivery. A local database transaction cannot atomically include an external service that does not share its transaction/idempotency protocol.

### 17.6 Why delivery does not live in crawlers

A crawler should not know applied state, bot secrets, or notification preferences. Sending directly from a crawler would mix responsibilities and couple snapshot collection to Telegram availability. The outbox permits retries, history, and eligibility changes independently of ingestion.

## 18. Security and secrets

### 18.1 Local trust boundary

The launcher binds loopback with debug/reloader disabled. Trusted hosts are restricted to localhost/loopback values. A random per-app token is embedded in the page and required on POST requests, compared with `secrets.compare_digest`.

This is a local-action safeguard, not authentication. A person able to load the page can obtain the token. Public hosting needs real access controls before exposing personal data or Telegram actions.

### 18.2 Browser and input protections

Responses include no-store caching, `nosniff`, and a CSP restricting scripts/styles/connections to local assets, with framing/base changes blocked. Request bodies are capped at 4,096 bytes. UI source descriptions remain text; alert markup escapes dynamic values.

SQL values are parameterized and sorts are allowlisted. Several adapters allowlist source/public URL hosts. Microsoft checks URL scheme/host presence rather than the same strict host policy. Shared provider HTTP calls can follow redirects, so this is not a comprehensive generic SSRF-defense framework.

### 18.3 Token persistence

`JOBCRAWLER_TELEGRAM_TOKEN` takes precedence. The UI reports only source/presence and cannot overwrite an environment-managed token.

Locally entered tokens are saved next to the database via a temporary file and atomic replacement. Windows DPAPI binds encryption to the current user. Other platforms use a plaintext payload with private file permissions: access restriction, not encryption at rest.

The token is excluded from SQLite, API output, normal history, and logs. Telegram errors do not echo raw token-bearing URLs or responses. Database, environment, and token files are ignored by source control.

### 18.4 Remaining private data and missing production features

The database still contains application marks, selected searches, chat identifiers, and message history. Omit it from an interview code package. Re-enter the bot token when moving Windows environments instead of transferring an encrypted token file.

There is no public account system, per-user authorization, tenant isolation, hosted HTTPS configuration, managed secret integration, or distributed rate limiter. Those are additional hosted-product requirements, not protections already provided by the local token.

## 19. Configuration and Windows operation

### 19.1 Parameter precedence

For CLI experiments, precedence is:

```text
company PARAMETERS < JSON parameter file < explicit CLI flags
```

Defaults are deep-copied per instance. Nested dictionaries merge; lists replace. Unknown top-level parameters are rejected. Native parameters inside source dictionaries pass through for experimentation and may be rejected or ignored upstream.

Common query/location and page/identity fields are controlled by the adapter, rather than blindly duplicating user values into conflicting native keys. Only Microsoft supports the shared remote-exclusion and optional-insights features.

Standard defaults have no cutoff. The UI independently defaults its date picker to yesterday. Parameter merging treats a `None` override as not supplied; if a customized provider default has a cutoff, constructing an explicit `SearchRequest(since_date=None)` is the unambiguous Python way to bypass it.

### 19.2 CLI usage and output

```powershell
# Start the UI and local scheduler.
.\start-app.bat

# Inspect merged defaults without a crawl or database open.
.\.venv\Scripts\python.exe -m jobcrawler --company microsoft --show-params

# Example bounded crawl: choose the date you actually want.
.\.venv\Scripts\python.exe -m jobcrawler --company amazon --query "Software Engineer" --location india --max-jobs 10 --since-date 2026-09-21

# Stop this checkout's web app without a keypress prompt.
.\stop-app.bat --no-pause
```

Exit 0 means complete bounded crawl; 1 means partial/failed crawl or storage error; 2 means invalid arguments. JSON goes to stdout and diagnostics to stderr. ASCII escaping preserves redirected JSON across Windows console encodings.

The CLI bypasses the web runner's busy/cooldown coordination. Avoid simultaneous CLI and web operation against the same database during normal use.

### 19.3 Start launcher

`start-app.bat` resolves its project relative to the script, detects Python 3.11+, creates `.venv` when missing, checks imports/dependencies, installs the backend when needed, and launches `python -m jobcrawler.web --open-browser` with forwarded options.

It checks that imported package code belongs to this checkout. Manual environment activation and machine-wide PowerShell policy changes are unnecessary. `start-app.cmd` forwards to it. First setup needs network access for packages; later starts reuse the environment.

The web entry point probes its port before creating database/scheduler state, reducing accidental duplicate starts on that port. It does not protect one database used through different ports.

### 19.4 Stop launcher

The batch file calls `scripts/stop-app.ps1`. The helper matches this checkout's virtual-environment executable and exact web module, checks identity again, then terminates its process tree. This includes Windows virtual-environment child processes and works with custom ports.

It does not kill all Python programs or an arbitrary port owner. Saved data and enabled preferences remain unchanged. Enabled scheduling resumes on next start.

Stopping is immediate, so active checks/deliveries may become interrupted/uncertain. Ctrl+C follows the cleanup path, closing the alert worker and waiting for the check executor. The batch launcher does not install a Windows service or login-start task.

### 19.5 Moving machines

Recreate `.venv`; do not copy it. Pause alerts, finish active work, stop the old app, and transfer the database to preserve identities, applied state, continuation, and notification history. Re-enter the token on the new Windows account/environment and keep old-device alerts paused to avoid independent duplicate notifications.

Browser preferences must be selected again. Detailed steps and troubleshooting are in [WINDOWS.md](WINDOWS.md).

## 20. Hosting options

This section is a design discussion. These deployment changes have **not** been implemented by writing this guide.

### 20.1 Options

| Option | Benefit | Operational cost/change |
| --- | --- | --- |
| Current Windows computer | Works with existing scripts | Must stay awake; no automatic service supervision |
| Dedicated home machine/VM | Uptime separate from daily laptop use | Updates, process supervision, backups |
| Single Railway service | Runtime off the local computer | Production entry point, persistent storage, protected access, one scheduler owner |
| Single VPS | Control over runtime and filesystem | OS, networking, TLS/access, recovery maintenance |
| One-shot scheduled worker | Process exits after bounded work | New orchestration command, durable state, nonoverlap lease |
| Distributed services | Independent scaling of API, crawling, delivery | Shared database, queues/claims, scheduler leadership, more operations |

### 20.2 Production serving

The current launcher uses Flask's development server. Flask recommends a dedicated WSGI server for production. Waitress is an option to evaluate because it supports Windows and runs a single process with threaded workers; it is not currently a declared dependency or configured entry point. [Flask deployment guidance](https://flask.palletsprojects.com/en/stable/deploying/), [Waitress guidance](https://flask.palletsprojects.com/en/stable/deploying/waitress/).

Loading the factory with its default arguments leaves scheduling off. Loading it with scheduling enabled in multiple processes risks duplicated work and incorrect startup recovery. Deployment must explicitly own and shut down the scheduler.

### 20.3 Railway approach

A first hosted design could keep one service and one scheduler owner. Railway volumes provide a persistent mounted directory; the SQLite path must point into it, and database initialization must occur at runtime rather than image build. [Railway volume documentation](https://docs.railway.com/volumes).

Required implementation/configuration work:

1. Add a production WSGI entry point and dependency.
2. Make bind/port/database settings configurable for the deployment environment.
3. Configure trusted hosts for the deployed hostname.
4. Add authenticated, HTTPS-protected access before exposing state or controls.
5. Supply the Telegram token through environment-managed secrets.
6. Persist and back up the database; test restore procedures.
7. Keep one replica/process with the present embedded scheduler, including restart/shutdown handling.
8. Add health/status monitoring for database, worker, failed checks, and deliveries.
9. Perform small source-access checks from that environment; cloud IP behavior can differ from a local connection.

Uploading Windows batch files alone does not provide this deployment. The current launcher intentionally assumes a loopback local server.

### 20.4 Why external scheduling needs a different command

Running the current single-company CLI every ten minutes does not execute alert capture/delivery or use the shared web guard. A finite scheduled job needs an orchestration command that acquires ownership, runs selected checks, captures observations/events, dispatches eligible work, saves state, and exits.

It also needs persistent storage between invocations and an overlap policy. This is a legitimate alternative to the long-running app, but it is additional implementation, not a scheduler switch already available.

## 21. Alternatives and tradeoffs

### 21.1 Fetching approach

| Option | Strength | Tradeoff / when appropriate |
| --- | --- | --- |
| Structured HTTP, current default | Lightweight, explicit data fields | Website contracts can change; best when public data endpoints exist |
| HTML/JSON-LD parsing, used selectively | Uses structured public pages | More requests and format sensitivity, as with Meta |
| Browser automation | Executes client-side-only interactions | Heavier, slower, selector/runtime maintenance; use only if simpler structures cannot supply data |
| Supported official integration/feed | More deliberate contract where available | May require access or omit needed data |

A browser is not inherently more reliable than HTTP. Both need validation and tests; select the smallest mechanism that obtains trustworthy fields.

### 21.2 Backend and modeling

| Option | Reason to consider | Current tradeoff |
| --- | --- | --- |
| Flask | Small synchronous pages/API | Fits the existing local workflow |
| FastAPI and typed request models | Larger API contracts and schema-driven validation | Migrating frameworks does not make existing synchronous requests asynchronous |
| Django | Accounts, admin, larger product conventions | More machinery than current local scope requires |
| Dataclasses, current | Lightweight explicit contracts | Handwritten validation is distributed |
| Validation-model library | Centralized field validation/schema generation | Added dependency/migration work if contracts expand |

### 21.3 Storage

| Option | Benefit | Cost |
| --- | --- | --- |
| SQLite, current | One file, transactions, easy setup | Concurrent-write and single-owner constraints |
| PostgreSQL | Shared storage for multiple users/processes | Service operation and SQL/schema/workflow migration |
| ORM | Structured persistence model and some database abstraction | Does not eliminate transaction or identity design decisions |
| JSON/CSV files | Convenient export | Poor fit for multi-record atomicity, uniqueness, and durable outbox updates |
| Document store | Flexible source-shaped payloads | Current normalized relations and unique-event policy naturally fit relational storage |

Changing the database alone does not make the scheduler distributed-safe. Locks, event claims, startup recovery, and user-specific state also need redesign.

### 21.4 Scheduling and work execution

| Option | Appropriate need | Additional responsibility |
| --- | --- | --- |
| Current thread loop | One process and one profile | App uptime and explicit single ownership |
| OS service/startup scheduler | Unattended local startup/supervision | Prevent duplicate instances and handle restarts |
| Scheduler library | Many calendars/profiles/misfire rules | Persistent schedules and scheduler leadership |
| RQ/Celery-style queue | Separate durable workers/backlogs | Broker, claims, idempotency, recovery, operations |
| Cron plus one-shot worker | Finite periodic execution | Durable workflow state and overlap lease |
| Async/concurrent HTTP | Hiding network waits across independent sources | Per-provider concurrency limits and additional race tests |

### 21.5 Notifications and frontend

Telegram is implemented. Email, desktop notifications, web push, or other chat channels could reuse event concepts, but each needs destination validation, transport semantics, retry/receipt policy, and privacy controls. Extract a small sender interface when a second real channel requires it; do not assume Telegram semantics apply everywhere.

Plain JavaScript fits the current forms, lists, and dialogs. A component framework becomes more useful with complex shared state, many screens, or a larger frontend team, at the cost of build/tooling maintenance.

Polling is simple and reload-friendly. Server-sent events could push one-way progress; WebSockets are a possibility for future bidirectional live interaction. Neither replaces durable backend progress.

## 22. Performance and growth

### 22.1 Work model

Let `K` be attempted yielded IDs, `P` search pages, `N` stored workspace jobs, and `M` source/feed candidates.

- Typical paginated search/detail work is roughly `P + K` calls before retries, probes, or insights.
- Meta fetches a sitemap and up to its candidate budget of detail pages, reusing matching details.
- Complete feeds can process `M` records even when only `K` are saved.
- ID deduplication uses sets with average constant-time membership and memory proportional to seen IDs.
- Workspace classification is linear in loaded rows; employer sorting is approximately `O(N log N)`.
- The workspace returns the selected lightweight collection as a whole; full descriptions load on demand.

These are algorithmic observations, not measured throughput claims. A generator API does not make complete-feed processing constant-memory.

### 22.2 Coverage versus freshness

Most providers restart from configured initial pages/offsets. Meta alone currently persists cross-run continuation. An update to an old posting buried beyond the cap can therefore be missed repeatedly if the source orders by posting date.

Even with continuation, a short recency window can expire before a slow full pass reaches a role. Possible improvements are verified native update filters, provider-specific continuation, periodic wider scans, and separate discovery/refresh schedules. Each trades request cost against completeness.

### 22.3 Illustrative capacity estimate

At an assumed 100,000 jobs and average 10 KB description, descriptions alone would be about 1 GB before other columns, indexes, histories, and database overhead. This is a planning example, not an observed dataset measurement.

Loading/sorting the full workspace is likely to need attention before dataclass construction. Measure request duration, source latency, payload size, database time, and memory before selecting infrastructure.

### 22.4 Staged growth

1. Add measurements and backup/restore verification.
2. Add server-side listing pagination, suitable indexes, and history retention.
3. Improve provider transport consistency and scan completeness.
4. Introduce production serving and authentication for hosting.
5. For multiple users, separate shared employer snapshots from user/profile-specific applied state, observations, destinations, and events.
6. Use shared database storage and durable job leases/claims before multiple workers.
7. Separate scheduler, crawling, and delivery only when their scaling/availability needs differ.

The global applied table and singleton alert profile cannot simply serve many users unchanged. A PostgreSQL migration without user isolation and ownership rules would be incomplete.

### 22.5 Known limitations and priorities

The present implementation has one profile, one app process per database, no public authentication, no automatic apply, no completed cloud/service setup, and a development server launcher. Source endpoints are externally controlled, source filters differ, some dates remain unknown, and bounded scans do not guarantee coverage.

Snapshots overwrite previous descriptions, histories are not automatically pruned, dependency ranges are not a complete lockfile, and field/transport validation is not fully uniform. `AlertManager` has grown to coordinate several responsibilities. Address these based on actual product needs rather than adding every alternative at once.

## 23. Testing and troubleshooting

### 23.1 Verification approach

Tests use synthetic provider-shaped fixtures, fake HTTP sessions/crawlers, temporary databases, injected Telegram transport, and controlled clocks. They exercise failures without live vacancies or real notifications. Fixtures should retain verified source field names rather than invented structures that merely satisfy the implementation.

Historical research and small live checks support source mapping but do not guarantee future source behavior.

| Test file | Methods | Main coverage |
| --- | --- | --- |
| [test_microsoft.py](backend/tests/test_microsoft.py) | 16 | Mapping, IDs, pagination, malformed responses, insights, ownership |
| [test_providers.py](backend/tests/test_providers.py) | 21 | Original sources, overrides, Oracle counts, Goldman fallback, 503 |
| [test_expanded_providers.py](backend/tests/test_expanded_providers.py) | 22 | Shared families, added sources, Meta budget/resume and failures |
| [test_repository.py](backend/tests/test_repository.py) | 13 | Stable identity, rollback, company separation, applied state, migrations |
| [test_service.py](backend/tests/test_service.py) | 8 | Partial/empty/failed outcomes, caps, CLI contract |
| [test_web.py](backend/tests/test_web.py) | 22 | Validation, token, worker, batches, cooldowns, history, applied state |
| [test_dates.py](backend/tests/test_dates.py) | 14 | Inclusive cutoffs, timezone/date precision, sorting, migrations |
| [test_alerts.py](backend/tests/test_alerts.py) | 29 | Baselines, versions, schedules, retries, uncertainty, profiles, secrets |
| **Total** | **145** | Offline suite |

Run from the project root:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -q
```

During this guide's preparation on 2026-09-22, **145 tests passed**. This is not a code-coverage percentage or proof that all employer endpoints currently work. Separate earlier launcher smoke checks covered custom ports, paths with spaces, repeated stop, and preservation of unrelated Python processes.

Useful future tests target new deployment entry points, multiple-process ownership, automated browser preference/race behavior, and fault injection across persistence boundaries. Avoid tests that only restate implementation without exercising meaningful invariants.

### 23.2 Operational diagnosis

| Symptom | Interpretation and response |
| --- | --- |
| Many saved, zero new | Existing identities or no new matching inserts; inspect counts separately |
| Complete plus scan warning | Valid bounded run with limited coverage; continue/increase a justified budget |
| Oracle reported-count discrepancy | Source mismatch, not automatic evidence of lost local rows |
| Goldman missing description | Restricted fallback may fail; never save fabricated text |
| Adobe 503 / source 429 | Respect cooldown; retain saved data |
| Meta zero matches with candidates remaining | Only a slice examined; continue same search |
| Undated section populated | No verified employer dates; do not substitute discovery time |
| Old posting qualifies | Check for a recent verified employer update |
| No initial alert backlog | First-enable baseline is working as designed |
| Worker stopped | Factory may have been loaded without scheduler enabled |
| No checks while PC sleeps/Python stops | Scheduler has no running process |
| Interrupted after restart | Prior run did not finish; committed snapshots remain |
| Telegram uncertain | Inspect the chat before explicit retry |
| Pending applied job disappears | Sender revalidated and cancelled it |
| Database unavailable | Inspect local storage/locking diagnostics, not source mappings |
| Stale local token | Reload the page after app restart |
| Port occupied | Stop the correct instance; do not start two against one database |

Do not repair a provider error by deleting history, disabling identity checks, claiming empty success, or inventing required fields.

## 24. Interview questions and answers

Use these answers as reasoning guides. Do not claim an implemented feature, production benchmark, or guarantee that the repository does not provide.

### 24.1 Project and architecture

**1. What problem does this solve?**

It centralizes discovery across inconsistent careers sources, separates recent employer activity from old discoveries, tracks applications, and sends controlled alerts. Data meaning and reliable repeated processing are harder than making the first HTTP request.

**2. Why begin with Microsoft?**

One real provider establishes a concrete contract before designing for every possible source. Expansion to 20 companies then tests that boundary. Shared orchestration avoids maintaining 20 independent applications.

**3. Is this a monolith or microservices?**

A modular monolith with background threads. Modules provide separation without deployment/network/distributed-transaction complexity that the current local workload does not require.

**4. What is the central abstraction?**

`JobCrawler` separates source ID discovery and normalized detail retrieval. The service calls it without knowing provider schemas and checks the returned identity before saving.

**5. How would you add another company?**

Implement or configure an adapter, establish stable identity and verified mappings, register its constructor/name, and add offline tests. Reuse the common service, storage, dates, and UI registry rather than duplicate them.

**6. Why separate search and details?**

Many sources return lightweight listings before full descriptions. The interface matches that workflow and supports a shared attempt cap. Full-feed sources can cache details and avoid a second request while preserving the contract.

**7. Which patterns are actually used?**

Strategy, Adapter, Repository, service layer, registry/factory-style lookup, dependency injection, generators, context managers, protocol templates, and a durable outbox. It is not event sourcing or distributed CQRS.

**8. Why not build one completely generic JSON-configured crawler?**

Sources differ in behavior as well as names: facet resolution, GraphQL artifacts, restricted fallback, and sitemap continuation need logic. Reuse protocol families where behavior is actually shared, and keep explicit validation elsewhere.

**9. What would you refactor as it grows?**

Consolidate transport behavior while preserving provider semantics. Split alert storage, policy, scheduling, and dispatch if they continue expanding. Add abstractions around real change points rather than hypothetical features.

### 24.2 Data and transactions

**10. Why retain both local and source IDs?**

The source ID addresses the employer, while the local integer key provides stable relationships. Company qualification prevents source-ID collisions; an employer display requisition may be different from both.

**11. Why do repeated crawls not duplicate jobs?**

SQLite enforces `UNIQUE(company, job_id)`. Saving refreshes the same local identity transactionally. The in-memory duplicate set reduces work, but the database constraint is the durable protection.

**12. Why avoid `INSERT OR REPLACE`?**

Identity replacement can behave as delete/insert and threaten stable references or personal state. Conflict-specific updates retain the local ID and first-seen value.

**13. How is a newly discovered job detected?**

From whether the identity insert actually succeeded within the save transaction. A pre-crawl snapshot would separate the detection decision from the write establishing it and could be stale.

**14. What if writing details fails after identity insertion?**

Both are in one job transaction and roll back together. Prior jobs remain committed. The failure is a local storage issue, not an employer fetch failure.

**15. Why separate applied state?**

Applied status is user-owned and must survive employer refreshes. Storing it separately prevents normalized source snapshots from resetting the user's work.

**16. Is the database event-sourced?**

No. Details are current snapshots. Check history and notification events serve operational history and deduplication; they do not reconstruct all previous descriptions.

**17. Why use JSON columns for lists?**

Current usage mainly displays location/insight values without relational queries over each element. JSON simplifies storage. Rich location analytics/indexing would justify normalized tables or another query approach.

**18. Why SQLite instead of PostgreSQL?**

Local single-user operation needs minimal setup and transactions more than many concurrent writers. PostgreSQL is an option for shared processes/users, but locks, scheduling, and personal-state keys must change too.

### 24.3 Dates and crawling

**19. Why not treat first-seen time as posting time?**

A months-old role can be discovered today. Substituting discovery would falsely label old jobs recent and reproduce the original user problem.

**20. How can an old posting qualify as recent?**

A verified recent employer update qualifies independently. Eligibility is posting OR update, with future values excluded. An update alert additionally requires the update itself to be recent.

**21. Why separate timestamp and date-only fields?**

A date alone does not establish an instant or timezone. Invented midnight UTC can shift the intended calendar-day cutoff. Explicit precision avoids false accuracy.

**22. What happens exactly at the cutoff?**

It qualifies. Comparison is inclusive after converting known timestamps to India dates. Tests cover the exact India-midnight boundary, invalid calendar dates, and month/year transitions.

**23. Why not stop at the first old posting?**

Source ordering may ignore employer updates, and later results may still qualify. Stopping based on posting alone silently drops valid updated jobs.

**24. What happens to undated roles?**

They remain saved and appear separately while filtering. They do not qualify for recent notifications. Unknown is not automatically old or new.

**25. Does a limit of 25 return 25 recent jobs?**

No. It limits unique IDs attempted, including failures and date-excluded jobs. Candidate discovery, retries, facet probes, and complete-feed requests can perform additional underlying work.

**26. How do you prevent endless pagination?**

Validate response/count shapes, deduplicate IDs, require page progress, and enforce page limits. Known Oracle overcounts become warnings only in the scoped case; repeated pages and malformed data remain failures.

**27. What is special about Meta?**

It inspects candidate pages to filter title/location. It saves a queue per search, prioritizes newly appearing sitemap IDs, handles reorder/removal, and reports candidate coverage separately from matched job attempts.

**28. Why not use sitemap last-modified values?**

They can reflect page/site maintenance rather than employer updates. The policy prefers missing data over an unsupported interpretation of recency.

**29. How are 429 and 503 handled?**

Transport retries run first. Typed errors then stop the provider and persist cooldowns where implemented, preserving saved jobs and allowing other batch companies to continue. Microsoft's separate final-503 handling currently differs from the common transport.

**30. Why retry POST at all?**

The provider POSTs being retried are read-only search/detail operations. Business side effects matter, not only the HTTP verb. This does not justify retries for automatic application submissions.

### 24.4 Concurrency and automation

**31. How does the UI remain responsive?**

The check-start route returns 202 after registering work. An executor worker performs the crawl while request threads serve saved data. The UI polls durable progress.

**32. How are overlapping checks prevented?**

Manual and scheduled requests share a start lock, active-check guard, and one-worker executor. This is designed for one process. Multiple processes require durable ownership/claiming, not more in-memory locks.

**33. Does it run exactly every ten minutes?**

The next attempt is due 600 seconds after the previous start. Busy work, upstream delays, sleeping the machine, or stopping the app can postpone it. There is no hard completion or notification latency guarantee.

**34. What happens when the app stops halfway through?**

Committed snapshots remain and running checks become interrupted at startup. Meta only saves continuation after successful persistence. Deliveries left in sending become uncertain because their external outcome may be unknown.

**35. Why not schedule in JavaScript?**

A closed/suspended browser tab cannot reliably own work. Backend scheduling persists timing and uses the same worker coordination independently of the UI.

**36. Can four Gunicorn workers make it faster?**

Not safely with the current scheduler and recovery design. Each process can own a runner and interpret another's work as interrupted. Introduce explicit scheduler leadership and durable job claims before using multiple workers.

### 24.5 Notifications and reliability

**37. How do you avoid alerting about every saved role on first setup?**

First enable baselines existing identities and employer updates. Later discoveries and advances are evaluated against that durable observation state.

**38. Why keep observation state separate from details?**

The current snapshot may lose/regress a source date. Notification history must retain its highest observed update and already-handled event versions despite those changes and restarts.

**39. What exactly is the deduplication key?**

Company-qualified job identity plus canonical current employer-update version, or the `published` marker. SQLite represents that as unique local job ID and version. Equivalent timestamp offsets normalize identically.

**40. Is delivery exactly once?**

No. Logical events are deduplicated and acknowledged sends are not automatically replayed. An unconfirmed request may already have arrived, so it becomes uncertain and needs explicit retry accepting duplicate risk.

**41. Why not mark sent before making the request?**

A crash before the request would lose the notification. Marking only afterward creates ambiguity if the send succeeds but the receipt is not committed. Persisted sending/uncertain states acknowledge that boundary instead of hiding it.

**42. What if the user applies before a retry?**

The sender reloads applied state and cancels the event. A small race remains when the user applies after the final check during an already-started external send.

**43. What happens when notification keywords change?**

The profile revision changes; pending old-profile events/deliveries are cancelled. A running old-revision check cannot notify under the new criteria. Baselines and successful event keys are retained.

**44. Can an identical crawl trigger another update alert?**

No. The employer update must advance and its version must be new. Local fetch time, unchanged fields, and insight-only changes do not represent employer updates.

**45. Why use digests?**

They reduce message count and noise while preserving role links and dates. Logical events remain separate from grouped delivery, allowing eligibility rechecks, splitting, and retry history.

### 24.6 Security, testing, and growth

**46. How are bot secrets protected?**

They are absent from database rows and normal API responses. Environment configuration takes priority; Windows local storage uses current-user DPAPI. Transport errors avoid exposing token-bearing URLs. Other systems use restricted files unless environment-managed secrets are supplied.

**47. Does the local token make public hosting safe?**

No. It protects local browser actions, not authenticated user identity. Hosting needs authentication/authorization, HTTPS, host configuration, durable storage, and scheduler ownership.

**48. How do you test unstable external sites?**

Use real-shaped synthetic fixtures and injected sessions to exercise malformed data, duplicates, wrong IDs, pagination, timeouts, rate limits, and partial failures. Use small live checks separately when verifying changed mappings.

**49. What is stronger evidence than a large test count?**

Specific invariants: stable identity, atomic rollback, inclusive/timezone date rules, applied-state preservation, unique event versions, and ambiguous-send recovery. Test count alone is not coverage or a correctness proof.

**50. How would you scale to many users or a million jobs?**

Measure first, then add paginated listings, indexes, retention, and user/profile-qualified state. Introduce a shared database and durable ownership before multiple workers. Preserve rate constraints and idempotency while increasing throughput.

**51. What would you improve first for maintainability?**

Unify transport semantics carefully, make migrations explicit, enforce foreign keys consistently, and split alert responsibilities if their complexity grows. These address existing pressure rather than speculative architecture.

**52. What should you avoid claiming?**

Complete source coverage, production/cloud readiness, exact ten-minute delivery, dates available for every provider, exactly-once Telegram delivery, or multi-process safety. Explain implemented guarantees and the concrete work needed to extend them.

## 25. Demo and post-interview follow-up

### 25.1 A five-minute demonstration

1. Explain the problem and show the common company selector/normalized job fields.
2. Browse saved Opportunities with a cutoff; show the separate undated tab.
3. Open details and distinguish posting, employer update, and local update.
4. Mark a sample role applied, show Applied, and undo if appropriate.
5. Show saved alert criteria, schedule status, and delivery history without exposing a token.
6. Explain a historical partial result or controlled fixture instead of promising a live source will respond.
7. Walk through one adapter and the transactional save path.

Use a disposable database or sanitized fixtures. A fake transport prevents a demo from contacting a real chat. The project does not require live employer availability to demonstrate its design through tests.

### 25.2 Code reading order

For an architecture walkthrough, read `models.py`, `crawlers/base.py`, one adapter, `service.py`, and `repository.py`. Then follow `web.py` into `checks.py`, and finish with `dates.py`, `alerts.py`, and `telegram.py` for correctness and reliability.

For a storage interview, start with `JobRepository.save()` and rollback/identity tests. For reliability, start with event uniqueness, delivery transitions, and controlled-clock tests.

### 25.3 Explaining difficult decisions

Employer recency example:

> The user was seeing old jobs because local discovery and employer activity are different. I introduced explicit timestamp/date-only fields, centralized inclusive comparison, retained unknown dates, and saved all snapshots while filtering visibility. UI and scheduling then shared one rule. The tradeoff is that sources without trustworthy dates cannot trigger recent-job alerts.

Delivery example:

> Retrying every failed HTTP call can duplicate a message when the response is lost after delivery. I separated known transient failure from unknown outcome, persisted attempts and receipts, and made uncertain delivery require explicit retry. That is more accurate than claiming exactly-once behavior the external interface cannot provide.

### 25.4 What to share afterward

Share the code, this guide, [WINDOWS.md](WINDOWS.md), synthetic response examples, and offline test instructions. Include the implemented scope and present limitations.

Exclude `.venv`, local databases, `.telegram-token` files, `.env`, personal browser/session data, and real recipient details. Review research artifacts before sharing for unintended captured data. Do not present hypothetical storage estimates as production benchmarks.

A possible follow-up note:

> The repository demonstrates a multi-provider crawler interface, normalized SQLite storage with stable identities, shared employer-date filtering, and persistent Telegram notification handling. Tests cover partial failures, date boundaries, rollback, and event deduplication. The current implementation is local and single-process; the guide explains the additional changes for hosted or multi-user deployment.

## 26. Glossary and references

### 26.1 Glossary

| Term | Meaning here |
| --- | --- |
| Adapter | Translates a source API/page into the common Job |
| ATS | Applicant tracking system behind a careers site |
| Business key | Company plus source job ID |
| Surrogate key | Stable local integer ID |
| Snapshot | Latest saved normalized details |
| Upsert | Insert or conflict-specific update |
| Atomic transaction | Changes commit or roll back together |
| Idempotency | Repetition produces no additional logical effect under its defined key |
| Deduplication | Detecting/rejecting repeated identities or event versions |
| Outbox | Durable pending messages recorded before external delivery |
| Baseline/high-water mark | Persisted observed identity/highest employer update |
| Cooldown | Time before another provider/send attempt is allowed |
| Backoff | Increasing delay after known transient failure |
| Partial failure | Useful results retained alongside unsuccessful work |
| Inclusive cutoff | Selected date itself qualifies |
| Date-only | Calendar date without asserted instant/timezone |
| UTC instant | Precise point in time |
| JSON-LD | Structured JSON embedded in public pages |
| Pagination | Fetching source results through pages/offsets |
| Continuation | Saved progress into remaining source candidates |
| WSGI | Python web-server/application interface used by Flask |
| DPAPI | Windows API for the local current-user token encryption |
| Revision | Version of saved alert criteria/destination |
| Uncertain | External send outcome cannot safely be established |

### 26.2 Local references

- [README.md](README.md): usage and overall behavior.
- [AGENTS.md](AGENTS.md): maintenance invariants and project conventions.
- [Crawler parameters](docs/crawler-parameters.md): common/native filters and experiments.
- [Employer dates](docs/employer-dates.md): verified mappings and shared policy.
- [Telegram alerts](docs/telegram-alerts.md): schedules, events, delivery, API behavior.
- [Original provider research](research/company-apis/README.md) and [expanded provider research](research/expanded-company-apis/README.md): recorded source discovery and historical checks.
- [Windows guide](WINDOWS.md): setup, migration, startup, shutdown.

Code links throughout this guide are the primary evidence for implemented behavior. Official SQLite, Telegram, Flask, and Railway sources are linked beside the external claims they support. When implementation changes, update the relevant explanations, examples, and interview answers together.
