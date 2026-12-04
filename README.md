# Job crawler

A local job-discovery application with a Python backend, a shared crawler contract, and SQLite storage. It uses Flask for the browser UI and `requests` for provider HTTP calls. Python 3.11 or newer is required.

Supported companies: **Microsoft, Oracle, Amazon, JPMorgan, Goldman Sachs, American Express, Walmart, Visa, Adobe, Atlassian, Uber, ServiceNow, Meta, Wells Fargo, Rippling, Mastercard, Netflix, eBay, Stripe, Airbnb, Morgan Stanley, and Walmart Workday**. Each has an editable `PARAMETERS` dictionary in its crawler module. See [crawler parameters and experiments](docs/crawler-parameters.md) for file links, native filters, and examples. Both the UI and CLI use the same registered crawlers and normalized output.

The [additional-company research](research/expanded-company-apis/README.md) records verified public requests, protocol mappings, and live results for the thirteen newly added sources. Meta uses a bounded sitemap scan because its anonymous search API returned errors; Stripe, Airbnb, and Atlassian filter complete public feeds locally.

For a detailed explanation of the architecture, stack, design patterns, crawler logic, database, alerts, tradeoffs, and interview Q&A, read [EXPLANATION.md](EXPLANATION.md).

[Documentation](docs/README.md) | [Feature technical notes and memory](features/README.md) | [Research](research/README.md)

## Open the application

For startup commands, log locations, and the offline verification command, see the [Windows operations guide](WINDOWS.md).

On Windows, double-click [`start-app.bat`](start-app.bat). It detects Python 3.11+ through `py -3` or `python`, creates a local virtual environment, installs missing dependencies, and opens the application at **http://127.0.0.1:8000**. First setup needs internet access. Later launches reuse the environment. Keep its terminal open while using the app; press Ctrl+C in that terminal to stop it. The existing `start-app.cmd` forwards to the same launcher.

Double-click [stop-app.bat](stop-app.bat) to stop this project's app and scheduled checks. Jobs and settings remain saved; enabled schedules resume on the next launch. See [the Windows guide](WINDOWS.md) for setup, shutdown, moving devices, and troubleshooting.

After adding crawlers or changing Python code, stop the existing server with Ctrl+C or `stop-app.bat`, launch it again, and refresh the browser. Starting a second copy now reports an occupied-port error before opening the database or browser; it does not replace a running server.

Or install and launch from the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ./backend
.\.venv\Scripts\python.exe -m jobcrawler.web --open-browser
```

Choose a company (or **All companies**), job title, location, and number of jobs to check, then click **Check for new jobs** or **Check all companies**. The company dropdown uses the shared provider registry. Each check runs in the background; you can browse saved jobs while it runs, reload the page, or return later to see the result. Only one check runs at a time.

**All companies** searches every registered provider in sequence using the same keyword and location, with the selected limit applied **per company**. Its progress and history show the outcome for each provider. A failed or rate-limited provider does not prevent the remaining providers from running. Providers already in a cooldown are skipped and reported. All-company browsing combines the saved collection even before a combined check has been run.

Switching companies loads that crawler's search defaults. Restart the server after editing a module's `PARAMETERS`; saved browser search preferences still apply on reload. The remote-inclusion control is enabled only for Microsoft, whose upstream mapping has been verified.

- **All available** shows the selected companies' collection, including jobs saved by the CLI, with applied jobs hidden.
- **New in latest checks** shows unapplied jobs whose `(company, job_id)` pair was first inserted in each company's latest check. A new database's first check counts every successfully saved job as new. Existing CLI jobs are not new. The company remains part of the identity, even when two companies use the same source ID.
- **Latest checks** shows jobs successfully saved or refreshed in each selected company's latest check.
- Open a job for its full description, posting date, work-site policy, and link to the company's careers page.
- **Recent checks** persists the last 20 check summaries per company, including failures and partial results. A check interrupted by an application restart is marked interrupted.

**Sort jobs** supports employer posting date (newest or oldest), **Updated here** (newest or oldest), and **New jobs first**. Unknown employer dates sort last. “Updated here” is the first-save time or the time this application observed changed job details; it is not an employer update timestamp. Repeated identical crawls and optional insight changes do not bump it. For existing jobs, their first-save time is the baseline until a subsequent content change is observed. Verified employer update fields are exposed separately; sources without them remain null.

**Posted or updated on or after** filters both saved Opportunities and new checks by either employer date, inclusively. The UI defaults to yesterday in India time (Asia/Kolkata); a selected date survives reloads and company switches. **Clear date filter** restores unfiltered browsing. Filtered results default to newest employer activity, with separate sorts for employer updates, posting dates, and local updates.

Older and future-dated jobs are hidden, not deleted. **Employer date unavailable** shows undated jobs separately when a cutoff is active; these do not qualify for recent-job alerts. Applied jobs remain accessible on their own page regardless of the Opportunities cutoff. A check's counts describe its saved cutoff; changing the UI date only changes the collection view until another check runs.

All fetched snapshots are retained. Check summaries distinguish checked, matched, older, undated, and future-dated jobs. `max_jobs` still limits IDs attempted, not the number of recent matches. A limit-reached message means more candidates may exist beyond the scan, even when no recent matches were found. See [employer dates and automation helpers](docs/employer-dates.md) for mappings and API examples.

Click **Mark as applied** on a job row or in its details to move it to the separate [Applied jobs page](http://127.0.0.1:8000/applied). This records your status locally; it does not submit an application to an employer. The applied date persists across refreshes and restarts. **Undo applied** moves it back to Opportunities. The Applied page supports the same company selection and sorting, plus most-recently-applied order. Opening the company's application link alone does not mark a job as applied.

Each check covers only the selected search and limit (1–200 jobs), not every vacancy at the company. A failed check never means there are no new jobs. The keyword search follows each provider's matching behavior.

Microsoft can temporarily return **HTTP 429**. The application now reports rate limiting instead of an opaque `RetryError`, stops additional detail requests when rate limited, and enforces a retry cooldown (the final `Retry-After` value, or 60 seconds when missing). Saved jobs remain available. This is an upstream limit, so a UI cannot guarantee every live check will succeed.

The UI server listens only on `127.0.0.1`, without debug mode. Run one application instance per database. The default database is `data/jobs.sqlite3` relative to the launch directory; the Windows launcher always uses the repository root. To change the port or database:

```powershell
.\.venv\Scripts\python.exe -m jobcrawler.web --port 8001 --db data/another.sqlite3
```

The web app adds `checks` and `job_state` tables automatically and migrates older `checks` tables with a nullable `parent_id` column for grouped company checks. `job_state` holds applied status and the locally observed content-update date, independently of refreshable job details. Existing job identities, details, and check history are preserved. The CLI now emits schema version 1.1 with additive employer-date fields and date-filter summary metadata; existing field meanings remain unchanged. A separate [check-response example](docs/check.example.json) documents the UI's progress and discovery metadata.

## Start on another Windows device

1. Install **Python 3.11 or newer** from [Python for Windows](https://www.python.org/downloads/windows/). Ensure either `py` or `python` works in a newly opened terminal.
2. Copy or clone this project into a writable local folder, such as `C:\Apps\JobScout`, and extract it if it is zipped. Keep `start-app.bat` beside the `backend` folder. **Do not copy `.venv`**: [Python environments must be recreated at their new location](https://docs.python.org/3/library/venv.html#how-venvs-work). No Node.js or separate database installation is needed.
3. Double-click **`start-app.bat`**. It sets up Python packages and opens the UI. No virtual-environment activation or PowerShell execution-policy change is needed.
4. **For notifications**, open **Telegram alerts**, enter the bot token on this device, select your chat and search preferences, and enable the ten-minute schedule. Keep the app window open, the computer awake, and internet connected. Closing only the browser leaves scheduled checks running.

For a fresh start, leave out the `data` folder when copying. To retain your jobs, applied marks, search settings, scan progress, and notification history, pause alerts and stop the app on the old device first, then copy **`data/jobs.sqlite3`** into `data` on the new device before its first launch. If you use a custom `--db` path, copy that database instead. Copying the entire database preserves the notification deduplication history. Browser-only preferences, such as the Opportunities date picker, are separate and need to be selected again.

Do not transfer `.telegram-token` files: Windows encrypts those for the original account. Re-enter the token in the new device's UI, or configure `JOBCRAWLER_TELEGRAM_TOKEN` there if you use environment-based secrets. Leave alerts paused on the old device when enabling them on the new one, so both machines do not send the same notifications independently.

The launcher also accepts the app's existing options from Command Prompt or PowerShell:

```powershell
.\start-app.bat --port 8001
.\start-app.bat --db "data\my-jobs.sqlite3"
```

If a copied or incomplete `.venv` cannot run, close the app, rename that folder to `.venv-old`, and launch again; keep your `data` folder. If port 8000 is occupied, stop the previous app instance. Changing the port alone does not make it safe to run two instances against the same database. If setup cannot download packages, check the connection and rerun the launcher. Setup failures remain visible in the terminal.

## Telegram alerts

Open **Telegram alerts** in the sidebar to save one alert search: select any companies (or select all), enter keywords and location, choose a per-company job limit, and enable **Newly discovered jobs**, **Newer employer updates**, or both. These settings live in SQLite and are separate from one-off Opportunities searches.

1. In Telegram, use [@BotFather](https://t.me/BotFather) and `/newbot` to create a bot.
2. Open your bot's chat and send `/start`. In Job Scout, paste the bot token, click **Find my chat**, and choose your private chat. Alternatively enter a numeric chat ID manually.
3. **Save alert settings**, then **Send test message**. Its result appears in notification history.
4. Turn on **Enable scheduled checks and Telegram notifications** and save again. You can change the search or pause alerts here at any time.

Keep the Python application running and the computer awake. The browser may be closed. The launcher starts the scheduler automatically. Companies become eligible on a staggered schedule, with a default minimum of 15 minutes between starts for the same company. Up to four companies crawl in parallel subject to upstream pacing and cooldowns. Missed scheduled runs coalesce into one pending run. Telegram batches eligible results separately.

Each run recalculates **yesterday in Asia/Kolkata**, covering yesterday and today. Applied, undated, older, and future-dated jobs do not trigger alerts. Existing saved jobs become the baseline the first time you enable alerts, so the current collection is not sent as a backlog. Once enabled, a job first seen in a later manual or scheduled crawl can qualify when encountered by the saved alert search. An existing job can alert again when its verified employer update advances. Local content changes never trigger an update alert.

Digests group eligible jobs with company, title, employer dates, and application links; large batches split into Telegram-sized messages. The queue and delivery history survive restarts. Successful event keys are never sent again. Temporary failures retry with backoff up to five attempts and honor Telegram's retry delay. Applied status and date eligibility are checked again immediately before each attempt. An uncertain delivery (for example a lost response or a crash during sending) requires a manual retry because Telegram does not provide a send-message idempotency key; the UI explains the duplicate risk. Editing search criteria or the destination cancels pending deliveries for the previous settings.

The bot token is never returned to the browser or stored in SQLite/history. A token entered through the UI is saved next to the database as an ignored `.telegram-token` file, encrypted for the current Windows user with DPAPI. On other platforms it is a private file with mode `0600`; use `JOBCRAWLER_TELEGRAM_TOKEN` to supply the secret through the environment instead. An environment token takes precedence and is changed outside the UI. Do not share the token file or local database. Run one app process per database.

See [Telegram setup, scheduling, and delivery rules](docs/telegram-alerts.md) for API details and troubleshooting. Hosting and automatic operating-system startup are separate from this local scheduler.

## Run from the CLI (optional)

From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ./backend
.\.venv\Scripts\python.exe -m jobcrawler --query "Software Engineer II" --location india --max-jobs 25
```

The command creates `data/jobs.sqlite3` and prints JSON. No copied cookies, CSRF tokens, or telemetry headers are needed for the public endpoints verified during development.

On macOS/Linux, use `.venv/bin/python` in place of `.\.venv\Scripts\python.exe`.

Useful options:

```powershell
# Include supplemental insights, and write the common JSON response to a file.
.\.venv\Scripts\python.exe -m jobcrawler --max-jobs 10 --include-insights > jobs.json

# Change the database, search, location, and remote inclusion.
.\.venv\Scripts\python.exe -m jobcrawler --db data/india.sqlite3 --query "Backend Engineer" --location india --no-include-remote

# List every option.
.\.venv\Scripts\python.exe -m jobcrawler --help

# Inspect and experiment with any company's editable defaults.
.\.venv\Scripts\python.exe -m jobcrawler --company oracle --show-params
.\.venv\Scripts\python.exe -m jobcrawler --company amazon --params-file docs/experiment.example.json
```

`--max-jobs` limits the number of unique positions attempted, including failed detail requests. The default is 25. Each provider uses its native search matching; the query is not an exact-title filter. `--include-remote` does not mean remote-only. Remote exclusion and supplemental insights are supported only for Microsoft. CLI settings override a JSON parameter file, which overrides the selected crawler's `PARAMETERS`.

The crawlers follow each source's offset or page-number convention, remove duplicate IDs, and stop at the configured limit or the end of results. HTTP calls have a configurable 30-second timeout (45 for Walmart), up to three retries for transient failures, and a default 0.25-second delay between requests. They honor `Retry-After` when retrying. A `max_pages` guard reports incomplete pagination explicitly.

Meta checks at most 50 candidate pages per run by default. Reaching that budget is a coverage warning, not a provider failure. The UI and scheduler persist the remaining sitemap IDs per search, continue on the next check, and prioritize newly appearing IDs. Reordering or removing sitemap entries does not invalidate the queue. Once a pass finishes, later checks start another pass to refresh existing listings. Different keywords, locations, or native filters have separate progress; changing the date cutoff or per-run job limit preserves it. Actual HTTP and invalid-page errors remain explicit. Coverage is gradual, so one limited check does not prove that no matching roles exist. CLI runs can still use `start_index` for a one-off slice; automatic persistence belongs to the UI/backend runner.

The Opportunities page shows the latest check time and refreshes automatically every 30 seconds while idle and more often during a check. Returning to the browser tab refreshes immediately. Reloading the page does not rerun a crawl or rewrite historical failures.

Oracle's careers API can report more jobs than it actually returns. After available listings have been fetched and the next offset is empty, the Oracle adapter records a coverage warning with both counts. Empty initial responses with a positive total, repeated pages, HTTP failures, and page-budget exhaustion remain errors. Other Oracle Recruiting tenants retain strict count validation.

Goldman Sachs sometimes returns a role with no description. For roles linked to its verified Oracle Recruiting tenant, the crawler retrieves the public description there and checks the job ID before saving. Missing or mismatched fallback details remain explicit errors; no placeholder descriptions are saved.

Workday providers such as Adobe can temporarily return **HTTP 503**. After the existing bounded HTTP retries, the current provider stops and enters a cooldown using the final `Retry-After` header (60 seconds if absent). The All companies check continues with other providers, and the scheduler can retry on its next due run. A 503 is not evidence of zero jobs. Check summaries show all errors, and the scan-limit notice is separate from failures.

Walmart's global search was verified, but India coverage remains unverified. Its search can include stale IDs; unavailable details produce a partial result while valid jobs remain saved. Amazon location input currently supports country names/codes; see the parameter guide for native location filters. Amazon supplies a posting calendar date in `posted_on`. Goldman Sachs normally has no verified posting date; when a missing description is recovered from its linked Oracle Recruiting tenant, the verified `ExternalPostedStartDate` is retained as `posted_at`. Date-only sources never receive an invented UTC timestamp.

## Shared response

Every provider returns the same [`Job`](backend/src/jobcrawler/models.py) model. The company-independent crawl service wraps saved jobs in a versioned response; see the full [example response](docs/response.example.json).

```json
{
  "schema_version": "1.1",
  "company": "microsoft",
  "status": "complete",
  "jobs": [],
  "errors": []
}
```

Each saved job has these fields:

| Field | Meaning |
| --- | --- |
| `id` | Local database identity, stable across refreshes. Added by storage, not by the provider. |
| `company`, `job_id` | Stable lowercase company identifier and the source position ID as a string. Together these identify a job uniquely. |
| `requisition_id` | Displayed job/requisition number, when provided. Microsoft uses a different ID for its detail endpoint. |
| `title`, `description` | Title and readable plain-text job description, retaining overview, responsibilities, and qualifications. |
| `job_url` | Public job page URL, suitable for opening the position and applying. |
| `posted_at` | Verified employer posting timestamp as ISO 8601 UTC, when available. |
| `posted_on` | Employer posting calendar date (`YYYY-MM-DD`) when a timezone-aware timestamp is unavailable. |
| `employer_updated_at`, `employer_updated_on` | Verified employer update timestamp or calendar date. Neither is a local crawl timestamp. |
| `locations` | List of source location names; empty when unavailable. |
| `department`, `profession`, `discipline` | Organizational and career classification, when provided. |
| `work_site` | Specific work-site policy, such as `3 days / week in-office`. |
| `work_location` | Provider's broad work arrangement, such as `onsite`. Kept separately because this may differ from the specific work-site policy. |
| `employment_type`, `role_type`, `travel` | Employment type, individual-contributor/manager classification, and travel requirement. |
| `insight_skills`, `insight_titles` | Optional names from the separate insights endpoint. These are supplemental provider insights, not verified requirements. |
| `fetched_at` | ISO 8601 UTC time when this job snapshot was fetched. |

Optional scalar values are `null` when unavailable. Insights are `null` when disabled, unavailable, or failed; empty lists mean the endpoint returned an empty mapping. Videos, promotional blogs, telemetry, rankings, applicant data, and raw API payloads are not stored. Descriptions are plain text, so a future frontend should render them as text.

With a cutoff, `jobs` contains matching snapshots and `undated_jobs` contains jobs without usable employer dates. `counts` reports all checked/saved snapshots, including older and future-dated records; `scan_limit_reached` reports when the attempt cap was reached. Without a cutoff, `jobs` retains the unfiltered behavior.

The response status is `complete` when the configured crawl finishes without search/detail errors, `partial` when some jobs are saved despite errors, and `failed` when errors prevent any job from being saved. A successful search with no matches is `complete`. A bounded run can be `complete` even when more source jobs exist beyond `--max-jobs`.

For bounded candidate scans, `scan_progress` reports `examined`, `total`, `remaining`, and `limit` (null for other crawlers). `scan_limit_reached` covers both the job cap and a provider candidate budget. Nonfatal source discrepancies appear in `warnings` (a list of messages) without changing the result status. UI checks persist company-qualified warnings and display them alongside the checked, saved, matched, undated, and newly discovered counts. Historical checks keep their original outcomes.

Errors contain `stage` (`search` or `details`), `job_id` (or `null` for search), and `message`. Failed detail requests do not overwrite previously stored snapshots. If optional insights fail, the job is still saved with null insights and a warning is written to stderr. Insights failure alone does not change the crawl status.

Exit code is `0` for complete crawls, `1` for failed/partial crawls or local storage failures, and `2` for invalid CLI arguments. A storage failure stops the run, writes a diagnostic to stderr, and does not emit a success response. Jobs committed before that failure remain saved.

## SQLite design

```text
jobs                              job_details
---------------------------       ---------------------------
id                PRIMARY KEY <--- job_record_id PRIMARY KEY, FOREIGN KEY
company                           title
job_id (source ID)                 description
first_seen_at                     job_url
last_seen_at                      posted_at
UNIQUE(company, job_id)            ...remaining normalized fields
```

`JobRepository.save()` upserts both rows in one transaction. The same `(company, job_id)` always retains its local `id`; `job_details.job_record_id` refers to that ID. Each job has one current detail row. Lists are stored as JSON text, other fields as ordinary columns. SQLite foreign keys are enabled.

Reruns refresh the snapshot and `last_seen_at`, while preserving `first_seen_at`. This is latest-snapshot storage, not description history. A refresh with insights disabled replaces previous insights with null. The crawler does not mark unseen positions as closed, because a filtered or limited search cannot establish that a job has closed.

Example query:

```sql
SELECT j.id, j.company, j.job_id, d.title, d.posted_at, d.work_site, d.job_url
FROM jobs AS j
JOIN job_details AS d ON d.job_record_id = j.id
WHERE j.company = 'microsoft';
```

## Code structure

```text
backend/src/jobcrawler/
  models.py              Common search and job dataclasses
  crawlers/base.py        JobCrawler interface and CrawlerError
  crawlers/microsoft.py   Microsoft requests, pagination, and field mapping
  crawlers/oracle.py      Oracle defaults and tenant configuration
  crawlers/jpmorgan.py    JPMorgan defaults and tenant configuration
  crawlers/amex.py        American Express defaults and tenant configuration
  crawlers/oracle_recruiting.py  Shared Oracle Recruiting protocol
  crawlers/amazon.py      Amazon defaults and API mapping
  crawlers/goldman_sachs.py  Goldman Sachs defaults and GraphQL mapping
  crawlers/walmart.py     Walmart defaults and persisted-query mapping
  crawlers/parameters.py  Parameter merging and common search defaults
  crawlers/common.py      Shared HTTP, validation, and pagination helpers
  text.py                HTML-to-text description conversion
  repository.py          SQLite schema, transactional upsert, and retrieval
  service.py             Provider-independent crawl orchestration and response
  providers.py           Shared company names and crawler registration
  cli.py                 Command-line arguments
  checks.py              Background checks and persistent progress/history
  alerts.py              Saved alert search, scheduler, and durable delivery queue
  telegram.py            Telegram Bot API transport and sanitized errors
  telegram_token.py      Local secret storage / environment override
  web.py                 Local Flask application and JSON endpoints
  templates/index.html   Application page
  static/                Browser JavaScript and CSS, with no frontend build step
```

Checks start on demand from the UI/CLI or from the optional Telegram alert schedule. The web launcher starts the local scheduler; alerts remain paused until configured and enabled. Both paths use the same check runner, crawl service, and repository.

## Add another provider

1. Add a class under `backend/src/jobcrawler/crawlers/` that implements `JobCrawler`.
2. Set a stable lowercase `company`, such as `example_company`.
3. Implement `search(request)` to yield unique string source IDs while handling that provider's pagination and limits.
4. Implement `fetch_job(job_id, *, location="")` to return the common `Job` model. Map missing optional fields to `None`, use UTC timestamps, and raise `CrawlerError` for upstream failures or invalid responses.
5. Implement `close()` if the adapter owns network resources. Provide an editable `PARAMETERS` dictionary exposed as `DEFAULT_PARAMETERS`, and accept `parameters`, `include_insights`, and `request_delay` constructor options. Register the constructor in `providers.CRAWLERS` and its display name in `providers.COMPANY_NAMES`. The UI and CLI pick it up automatically. Set `supports_remote_filter = True` only after verifying remote exclusion.
6. Add offline adapter tests for its real response shape. Reuse the existing service and repository.

Programmatic usage:

```python
from jobcrawler.crawlers.microsoft import MicrosoftCrawler
from jobcrawler.models import SearchRequest
from jobcrawler.repository import JobRepository
from jobcrawler.service import crawl

with MicrosoftCrawler() as crawler, JobRepository("data/jobs.sqlite3") as repository:
    result = crawl(crawler, repository, SearchRequest(query="Software Engineer II", location="india", max_jobs=10))
    response = result.to_dict()
    saved_job = repository.get("microsoft", "1970393556991508")
```

## Tests

After installation, from the repository root:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
```

Tests are offline and use synthetic payloads shaped like the live API. They cover normalization, pagination, limits, bad responses, optional insights, partial failures, the CLI response, persistent storage, stable identities, foreign keys, and atomic rollback.

The original twenty adapters passed small live checks during development on 2026-09-22. Walmart's earlier check preserved two jobs while reporting one stale listing. The thirteen additional adapters each completed a one-job crawl into an in-memory database. See the [original request evidence](research/company-apis/README.md), [additional-company research](research/expanded-company-apis/README.md), and [parameter guide](docs/crawler-parameters.md) for source-specific limitations.

The implementation was checked against Microsoft's public [search](https://apply.careers.microsoft.com/api/pcsx/search?domain=microsoft.com&query=Software%20Engineer%20II&location=india), [position details](https://apply.careers.microsoft.com/api/pcsx/position_details?domain=microsoft.com&position_id=1970393556991508), and [insights](https://apply.careers.microsoft.com/api/pcsx/position_insights?domain=microsoft.com&position_id=1970393556991508) responses on 2026-09-22. These website endpoints can change; keep their mapping inside the Microsoft adapter and refresh the adapter tests when the response shape changes.
