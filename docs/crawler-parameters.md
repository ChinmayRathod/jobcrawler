# Experiment with crawler parameters

The UI and CLI share 22 registered provider entries. Each company module has a `PARAMETERS` dictionary near the top. Edit that dictionary, restart the application, and select the company to load its defaults. The browser restores your last submitted search on reload; switch to another company and back to load freshly edited defaults. Form values override the defaults for that check.

| Company / CLI key | Parameter file | Implementation |
| --- | --- | --- |
| Microsoft / `microsoft` | [microsoft.py](../backend/src/jobcrawler/crawlers/microsoft.py) | Public careers search, details, optional insights |
| Oracle / `oracle` | [oracle.py](../backend/src/jobcrawler/crawlers/oracle.py) | Oracle Recruiting, site `CX_45001` |
| Amazon / `amazon` | [amazon.py](../backend/src/jobcrawler/crawlers/amazon.py) | Amazon Jobs search and exact requisition lookup |
| JPMorgan / `jpmorgan` | [jpmorgan.py](../backend/src/jobcrawler/crawlers/jpmorgan.py) | Oracle Recruiting, site `CX_1001` |
| Goldman Sachs / `goldman_sachs` | [goldman_sachs.py](../backend/src/jobcrawler/crawlers/goldman_sachs.py) | Public GraphQL role search and details |
| American Express / `amex` | [amex.py](../backend/src/jobcrawler/crawlers/amex.py) | Oracle Recruiting, site `CX_1` |
| Walmart / `walmart` | [walmart.py](../backend/src/jobcrawler/crawlers/walmart.py) | Public persisted GraphQL queries |
| Visa / `visa` | [visa.py](../backend/src/jobcrawler/crawlers/visa.py) | Workday CXS |
| Adobe / `adobe` | [adobe.py](../backend/src/jobcrawler/crawlers/adobe.py) | Workday CXS |
| Atlassian / `atlassian` | [atlassian.py](../backend/src/jobcrawler/crawlers/atlassian.py) | Complete listings and detail feed |
| Uber / `uber` | [uber.py](../backend/src/jobcrawler/crawlers/uber.py) | Oracle Recruiting, site `UberCareers` |
| ServiceNow / `servicenow` | [servicenow.py](../backend/src/jobcrawler/crawlers/servicenow.py) | SmartRecruiters Posting API |
| Meta / `meta` | [meta.py](../backend/src/jobcrawler/crawlers/meta.py) | Public sitemap and JobPosting JSON-LD |
| Wells Fargo / `wells_fargo` | [wells_fargo.py](../backend/src/jobcrawler/crawlers/wells_fargo.py) | Workday CXS |
| Rippling / `rippling` | [rippling.py](../backend/src/jobcrawler/crawlers/rippling.py) | Public Algolia search and structured ATS pages |
| Mastercard / `mastercard` | [mastercard.py](../backend/src/jobcrawler/crawlers/mastercard.py) | Workday CXS |
| Netflix / `netflix` | [netflix.py](../backend/src/jobcrawler/crawlers/netflix.py) | Eightfold apply/v2 |
| eBay / `ebay` | [ebay.py](../backend/src/jobcrawler/crawlers/ebay.py) | Workday CXS |
| Stripe / `stripe` | [stripe.py](../backend/src/jobcrawler/crawlers/stripe.py) | Greenhouse public board |
| Airbnb / `airbnb` | [airbnb.py](../backend/src/jobcrawler/crawlers/airbnb.py) | Greenhouse public board |
| Morgan Stanley / `morgan_stanley` | [morgan_stanley.py](../backend/src/jobcrawler/crawlers/morgan_stanley.py) | Workday CXS |
| Walmart Workday / `walmart_workday` | [walmart_workday.py](../backend/src/jobcrawler/crawlers/walmart_workday.py) | Workday CXS |

Oracle, JPMorgan, and Amex have independent defaults and share protocol code in `oracle_recruiting.py`. No changes to the service, response model, or database are needed to switch companies.

Uber also reuses the Oracle Recruiting protocol. Visa, Adobe, Wells Fargo, Mastercard, eBay, Morgan Stanley, and Walmart Workday share `workday.py`; Stripe and Airbnb share `greenhouse.py`. Their defaults remain independent. The [additional-company guide](../research/expanded-company-apis/README.md) documents native settings, request evidence, and filtering behavior for all thirteen added sources.

## Common parameters

Change these entries inside the selected module's existing dictionary; keep its provider-specific entries:

```python
"query": "Software Engineer",
"location": "india",
"include_remote": True,
"max_jobs": 10,
"since_date": "2026-09-21",  # Or None for no date filter.
"max_pages": 100,
"timeout": 30,
"request_delay": 0.5,
```

| Parameter | Effect |
| --- | --- |
| `query` | Provider keyword search. Matching and title equivalence are determined by the source. |
| `location` | Provider location filter. An empty string removes the common location filter; native filters can still apply. See the source notes below. |
| `include_remote` | Keep `True` for sources other than Microsoft. Only Microsoft currently supports excluding remote jobs with `False`; it is not a remote-only option. |
| `since_date` | Optional inclusive employer posting/update calendar cutoff, `YYYY-MM-DD`. Defaults to null; CLI `--since-date` overrides it. Applied after normalization by the shared crawl service. |
| `max_jobs` | Maximum unique job IDs attempted, including unavailable details. Defaults to 25. The UI accepts 1–200. |
| `max_pages` | Maximum search pages per run. Reaching this guard before the requested search finishes reports an error, preserving jobs already saved. |
| `timeout` | Timeout in seconds passed to each HTTP request. Defaults to 30, or 45 for Walmart. Retries can make total elapsed time longer. |
| `request_delay` | Seconds between successive provider calls. Defaults to 0.25. |
| `search_params` | Native source search parameters, described below. |
| `detail_params` | Additional native detail parameters. The requested identity and required response expansions take precedence. |

Each instance copies its parameters, so experiments do not mutate other instances. Parameter overrides recursively merge dictionaries and replace lists. Unknown top-level keys are rejected; native keys inside `search_params` and `detail_params` are passed through for experimentation. Upstream APIs may reject or ignore unsupported values.

## Run without editing Python

Use a JSON parameter file to keep different experiments. [experiment.example.json](experiment.example.json) works with any company:

```powershell
# Inspect the settings without making HTTP requests or opening the database.
.\.venv\Scripts\python.exe -m jobcrawler --company oracle --show-params

# Apply a parameter file, then override one field for this run.
.\.venv\Scripts\python.exe -m jobcrawler --company amazon --params-file docs/experiment.example.json --query "Backend Engineer" --show-params

# Remove --show-params to crawl, save to SQLite, and print the common JSON response.
.\.venv\Scripts\python.exe -m jobcrawler --company amazon --params-file docs/experiment.example.json

# Choose another registered company.
.\.venv\Scripts\python.exe -m jobcrawler --company jpmorgan --query "software" --location India --max-jobs 5
```

CLI precedence is **module `PARAMETERS` < JSON file < explicit CLI flags**. `--params-file` applies to the selected company. `--show-params` shows merged settings; the adapter derives the final provider request from those settings. Query, location, and page progression are controlled by the common inputs, so set `query` instead of also setting a native `keyword` or `base_query`.

To run a global search from Windows PowerShell, put `"location": ""` in the JSON file; this avoids older PowerShell versions dropping empty command-line arguments. The UI also accepts a blank location.

## Native search settings

| Source | Editable defaults | Pagination |
| --- | --- | --- |
| Microsoft | `search_params: {"start": 0, "sort_by": "timestamp", "hl": "en"}`; `detail_params: {"hl": "en"}` | `start` is the initial offset. The source controls the page size; advance by actual results received. |
| Oracle / JPMorgan / Amex | `search_params: {"limit": 25, "offset": 0, "sortBy": "POSTING_DATES_DESC"}` | `offset` is the initial offset; `limit` requests the page size. Remaining native search entries become Oracle finder fields. |
| Amazon | `search_params: {"result_limit": 10, "offset": 0, "sort": "recent"}` | `offset` is the initial offset; `result_limit` requests the page size. |
| Goldman Sachs | `page: {"pageSize": 20, "pageNumber": 0}`, `sort: {"sortStrategy": "POSTED_DATE", "sortOrder": "DESC"}`, `experiences: ["EARLY_CAREER", "PROFESSIONAL"]`, `filters: []` inside `search_params` | `pageNumber` is zero-based. Lists such as `experiences` are replaced when overridden. |
| Walmart | `locale: "en_US"`, `direct_search: true`, `active_tab: "jobs"`, `job_page: 0`, `content_page: 0`, `future_roles_page: 0`, `management_levels: []` inside `search_params` | `job_page` is zero-based. The verified API returns ten jobs per page; no page-size control was verified. |

Microsoft's `--include-insights` is optional and available only for Microsoft. Other providers reject it explicitly. `--no-include-remote` is also supported only for Microsoft; the UI disables this control for other companies.

Amazon's `location` accepts a name from the editable `country_codes` dictionary or a three-letter country code such as `IND`. The request uses `normalized_country_code[]`; the similarly named `country[]` parameter was ignored during discovery. For native city filters, set `location` to an empty string and experiment with `search_params["normalized_city_name[]"]`. Arbitrary city text in the common location field is rejected rather than silently producing a global search. Only country filtering was live verified.

For Oracle Recruiting, finder values containing commas, semicolons, or double quotes are rejected because they conflict with finder delimiters. Use a simple location such as `India`, or leave `location` empty and supply a tenant-specific native `locationId` after verifying it with that careers site. Tenant location IDs are not interchangeable.

Oracle alone tolerates a reported total that exceeds the available listings after pagination ends, recording a source-coverage warning. This does not relax repeated-page, HTTP-error, initial-empty-page, or scan-limit checks.

For Goldman Sachs, a nonempty common `location` builds a `LOCATION` filter and replaces any native location filter. Set `location` to an empty string to control all filters yourself. For example, the verified India filter is:

```json
{
  "location": "",
  "search_params": {
    "page": {"pageSize": 5},
    "filters": [{
      "filterCategoryType": "LOCATION",
      "filters": [{"filter": "India", "subFilters": []}]
    }]
  }
}
```

Walmart combines `query` and `location` into its public job-search text and retains the returned refined query, filters, and anonymous thread ID while paging. `search_query_id` and `detail_query_id` are editable because the website's persisted queries may change. Keep `active_tab` set to `jobs`; the adapter collects current job results only. India coverage remains unverified: the discovery request returned zero jobs. A global `software engineer` search retrieved jobs successfully but also included a stale ID whose details returned 404; such a run is reported as `partial` with valid jobs retained.

## Use the shared interface from Python

```python
from jobcrawler.crawlers.amazon import AmazonCrawler
from jobcrawler.repository import JobRepository
from jobcrawler.service import crawl

with AmazonCrawler(parameters={
    "query": "software engineer",
    "location": "india",
    "max_jobs": 5,
    "search_params": {"result_limit": 5},
}) as crawler, JobRepository("data/experiments.sqlite3") as repository:
    request = crawler.search_request()
    result = crawl(crawler, repository, request)
    print(result.to_dict())
```

`crawler.search()` uses configured defaults and yields deduplicated source IDs. `crawler.search_request(query="Python")` builds a common request with an override. Passing an explicit `SearchRequest` to `search()` or `crawl()` makes that request authoritative for its common fields. `fetch_job(job_id)` retrieves full details and returns the common `Job` model. The shared service persists those jobs and reports search/detail failures in the existing version 1.1 output.

Descriptions are plain text. Missing optional values remain null. Amazon supplies `posted_on` without inventing a timezone; the verified Goldman GraphQL detail query has no posting date. Goldman roles with missing descriptions can use the linked `hdpc.fa.us2.oraclecloud.com` / `LateralHiring` fallback, which supplies `ExternalPostedStartDate` as `posted_at` when available. Other Goldman roles retain null posting dates. Source public job IDs are kept separate from internal identifiers and SQLite row IDs.

## Verification and request evidence

Small live adapter checks on 2026-09-22 retrieved job details for all seven companies, using an in-memory database. Walmart's three-ID check saved two jobs and reported one unavailable listing. Offline tests cover mapping, identity, pagination, duplicate pages, partial failures, malformed responses, rate limits, configuration isolation, CLI overrides, and UI defaults.

The six-source [request research](../research/company-apis/README.md) includes replayable curl commands, bodies, and response-field evidence. These public website APIs can change; keep source-specific adjustments inside the crawlers.

The [additional-company research](../research/expanded-company-apis/README.md) adds thirteen successful one-job adapter checks and request records. Meta's `max_scan_jobs` bounds pages scanned before local filtering; reaching this limit reports incomplete coverage, and `start_index` allows a best-effort continuation. The complete-feed sources (Atlassian, Stripe, Airbnb) have no server page-size control. Workday calendar dates and unverified creation/update timestamps remain null in `posted_at`.

Employer date-only values and verified update fields now support a shared cutoff across every adapter; see [employer dates](employer-dates.md). A direct `search()` call still yields candidate IDs; use `crawl()` to normalize, classify, save, and return date-filtered results.
