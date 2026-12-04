# Public careers API integration research

Verified on **2026-09-22** with small public HTTP requests. Search and job-detail retrieval worked for all six companies without copied account cookies or authentication tokens. The existing Python `JobCrawler` interface can support them with **four adapter implementations**: Oracle Recruiting (three configurations), Amazon, Goldman Sachs, and Walmart.

This directory preserves the discovery-stage request captures, implementation plan, and real response samples mapped into the `Job` model. All six adapters are now implemented and registered alongside Microsoft. See [crawler parameters and experiments](../../docs/crawler-parameters.md) for the current implementation and editable defaults; the research below records the original observations.

## Results

| Company / proposed key | Source | Verified behavior | Remaining limits |
|---|---|---|---|
| Oracle / `oracle` | Oracle Recruiting, tenant `eeho.fa.us2.oraclecloud.com`, site `CX_45001` | India search, two pages, expanded details | Tenant-specific location and flex-field configuration |
| Amazon / `amazon` | `www.amazon.jobs/en/search.json` | India + keyword filtering, two pages, exact ID lookup with full descriptions | Posting date has day precision; remote filtering needs a separately verified mapping |
| JPMorgan / `jpmorgan` | Oracle Recruiting, tenant `jpmc.fa.oraclecloud.com`, site `CX_1001` | India search, two pages, expanded details | Same protocol as Oracle, different site and location IDs |
| Goldman Sachs / `goldman_sachs` | `api-higher.gs.com/gateway/api/v1/graphql` | Keyword search, two global pages, India filter, details by external source ID | The verified detail query does not provide a posting date |
| Amex / `amex` | Oracle Recruiting, tenant `egug.fa.us2.oraclecloud.com`, site `CX_1` | India search, two pages, expanded details including Hybrid workplace | The older `aexp.eightfold.ai/careers` URL returned 404 |
| Walmart / `walmart` | `careers.walmart.com/api/graphql` | Open-job search, second page, bulk detail retrieval | India query returned zero; page overlap observed; persisted query IDs can change |

The sample search queries differ, so their counts are not comparable. Exact observed IDs, counts, and limitations are in [verification.json](verification.json). These probes establish extraction feasibility, not exhaustive coverage or production readiness.

## Reproduce the curl requests

From the repository root in PowerShell, run any of these small search requests:

```powershell
./research/company-apis/replay.ps1 -Company oracle
./research/company-apis/replay.ps1 -Company amazon
./research/company-apis/replay.ps1 -Company jpmorgan
./research/company-apis/replay.ps1 -Company goldman_sachs
./research/company-apis/replay.ps1 -Company amex
./research/company-apis/replay.ps1 -Company walmart
```

Add `-Stage detail` to fetch the recorded example job. Saved detail IDs may expire; replace the ID with one from a fresh search. The script invokes `curl.exe` with the exact URL, parameters, and body in [requests.json](requests.json). Walmart gets a fresh anonymous search thread identifier. No application submission, profile update, or login endpoint is called.

For Oracle Recruiting, this is the essential search command (one line, PowerShell compatible):

```powershell
curl.exe --get 'https://eeho.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions' --header 'Accept: application/json' --data-urlencode 'onlyData=true' --data-urlencode 'expand=requisitionList' --data-urlencode 'finder=findReqs;siteNumber=CX_45001,keyword=software,location=India,limit=2,offset=0,sortBy=POSTING_DATES_DESC'
```

Change the host and site number using the table above for JPMorgan and Amex. Details use:

```powershell
curl.exe --get 'https://eeho.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails' --header 'Accept: application/json' --data-urlencode 'onlyData=true' --data-urlencode 'expand=all' --data-urlencode 'finder=ById;Id=336143,siteNumber=CX_45001'
```

Amazon's search and detail lookup use the same endpoint:

```powershell
curl.exe --get 'https://www.amazon.jobs/en/search.json' --data-urlencode 'base_query=software engineer' --data-urlencode 'normalized_country_code[]=IND' --data-urlencode 'sort=recent' --data-urlencode 'offset=0' --data-urlencode 'result_limit=2'
curl.exe --get 'https://www.amazon.jobs/en/search.json' --data-urlencode 'job_id_icims[]=10554622' --data-urlencode 'result_limit=1'
```

Goldman's GraphQL documents and variables are in the body files:

```powershell
curl.exe 'https://api-higher.gs.com/gateway/api/v1/graphql' --header 'Content-Type: application/json' --data-binary '@research/company-apis/bodies/goldman-search.json'
curl.exe 'https://api-higher.gs.com/gateway/api/v1/graphql' --header 'Content-Type: application/json' --data-binary '@research/company-apis/bodies/goldman-detail.json'
```

Walmart's detail request is also directly replayable; use the script for a fresh search context:

```powershell
curl.exe 'https://careers.walmart.com/api/graphql' --header 'Content-Type: application/json' --data-binary '@research/company-apis/bodies/walmart-detail.json'
```

HTTP 200 alone does not establish success. Check GraphQL `errors`, tool status, and the expected data paths below. `replay.ps1` is a transport probe and intentionally prints the raw response for inspection.

## Implement the existing interface

The actual contract is in `backend/src/jobcrawler/crawlers/base.py`:

```python
class JobCrawler(ABC):
    @property
    @abstractmethod
    def company(self) -> str: ...

    @abstractmethod
    def search(self, request: SearchRequest) -> Iterator[str]: ...

    @abstractmethod
    def fetch_job(self, job_id: str, *, location: str = "") -> Job: ...

    def close(self) -> None: ...
```

`search` owns pagination and yields unique IDs. `fetch_job` retrieves a complete job and maps it into `Job`. Keep HTML cleanup in the existing `html_to_text` helper. Raise `CrawlerError` for upstream HTTP errors, malformed payloads, expired jobs, missing required fields, or identity mismatches. Close only sessions the adapter owns.

`service.crawl` already deduplicates, enforces `max_jobs`, persists records, and reports partial failures. `JobRepository` already separates `(company, job_id)` identity from job details. Neither needs provider-specific branching for these sources.

Suggested files:

```text
backend/src/jobcrawler/crawlers/
    oracle_recruiting.py   # Configured for oracle, jpmorgan, amex
    amazon.py
    goldman_sachs.py
    walmart.py
```

Use a small configuration object for Oracle host, site number, company key, and public job URL prefix. Avoid inheriting from `MicrosoftCrawler`: its endpoint protocol and field names are specific to Microsoft.

Register factories in `cli.CRAWLERS`. The CLI currently passes `include_insights` and `request_delay` to every factory. New factories must handle that signature; reject an unsupported `--include-insights` request clearly, or make the CLI capability-aware. Do not populate Microsoft-style `insight_skills` with ordinary job requirements.

### Oracle, JPMorgan, and Amex

- `search`: GET `recruitingCEJobRequisitions`; read `items[0].requisitionList`, yield each `Id` as a string. Use `items[0].TotalJobsCount`, not the outer response's `count` or `hasMore`, which describe the wrapper resource.
- Put `limit` and `offset` **inside the `findReqs` finder**. Advance by returned record count; stop on empty results, no new IDs, the reported total, or the requested unique-job limit. Detect repeated pages as incomplete upstream behavior.
- `keyword`, `location=India`, and `sortBy=POSTING_DATES_DESC` worked. For arbitrary cities, resolve a tenant-specific location and use its `locationId`/level. Do not copy a location ID from another tenant. The finder is its own delimiter-based expression; build and encode it deliberately, including values containing commas or semicolons.
- `fetch_job`: GET `recruitingCEJobRequisitionDetails` with `finder=ById;Id=<ID>,siteNumber=<SITE>` and `expand=all`. Require one matching `items[]` entry. Expansion exposes `secondaryLocations`, work locations, and flex fields.
- Description: combine the external description, responsibilities, and qualifications. Do not extract `Internal*` fields. `ShortDescriptionStr` alone is insufficient.
- `Id` is the public requisition number used by search/detail URLs. `RequisitionId` is a different internal numeric identifier. Use `Id` for both common `job_id` and public `requisition_id`; the current contract has no separate field for Oracle's internal ID.

### Amazon

- `search`: GET `search.json`; read `jobs[]`, yield `id_icims`. Paginate with `offset` and `result_limit`, using `hits` plus duplicate/empty-page guards.
- Use `base_query` for keywords and `normalized_country_code[]=IND` for India. A probe using `country[]=IND` did not enforce the country filter. Verify the echoed `job_posting_search_request` JSON: it should contain the intended query and normalized-country facet.
- `fetch_job`: GET the same endpoint with `job_id_icims[]=<ID>`; require the returned record's ID to match. This worked without prior search state. The search record already contains full descriptions and qualifications, so a bounded per-crawl cache can avoid redundant requests.
- Preserve `id_icims` as identity; `id` is a different UUID. Construct the public URL from returned `job_path` with a trusted base URL.
- `locations[]` contains JSON-encoded strings in the observed response. Parse each and preserve multiple locations. `posted_date` is a date such as `September 21, 2026`, with no time or timezone. The repository guide requires UTC timestamps, so this proof leaves `posted_at` null and retains the source date in the research capture. Do not invent midnight UTC. A future date-precision field could preserve this date for display. `updated_time` is relative human text and is not the posting date.

### Goldman Sachs

- `search`: POST `GetRoles`; read `data.roleSearch.items`, total from `data.roleSearch.totalCount`.
- Variables: `searchQueryInput.page.pageNumber` starts at 0; `pageSize`, `sort`, `experiences`, `searchTerm`, and `filters` are provider-specific. The saved India filter uses `LOCATION` with `filter: "India"`; it was tested successfully.
- Yield `externalSource.sourceId`, not `roleId`. `roleId` includes a career-category suffix, while the detail API and public URL accept the external ID.
- `fetch_job`: POST `GetRoleById` with `externalSourceId` and `externalSourceFetch: true`; read `data.role`. Public link: `https://higher.gs.com/roles/<sourceId>`.
- Use `descriptionHtml`, `locations`, `division`, and `jobFunction`. The verified query has no posting date or work arrangement: emit null. `corporateTitle` such as Associate is seniority, not the common contributor/manager `role_type`.
- Check both GraphQL errors and role availability (`status`, `applyActive`). Keyword matches can be broad; one global sample was a notice-of-filing role. Any exclusion of legal notices should be an explicit product rule.

### Walmart

- `search`: POST the persisted `ChatBasedJobSearchQuery` to `/api/graphql`; its verified ID is in `bodies/walmart-search.json`. This is the search interface used by the current public site, with `direct_search: true` and `channel: "job_search"`.
- Read successful `data.jobSearchAssistant.tool_messages[].artifact.jobs[]`; yield `job_id`. Do not merge `future_roles`, `content_results`, or the assistant's narrative into job listings. Validate tool status, even on HTTP 200.
- Keep the anonymous `thread_id`, returned `refined_query`, and filters during pagination. Increment `context.job_search_context.job_page`. Page 1 was verified, but two IDs overlapped page 0 and the total changed. Deduplicate and bound the crawl; this is not a stable snapshot suitable for declaring absent jobs closed.
- `fetch_job`: POST persisted `FetchBulkUnifiedJobDetails`, with `jobIds: "<ID>"`, **`languageCode: "101"`**, and `isExternal: true`. The English detail language code is `101`; the search locale is `en_US`. Read `data.bulkUnifiedJobDetails[]` and match `jobId`.
- Use `jobPostingDescription` when available; it includes the full posting. Otherwise combine `description`, `minimumQualification`, and `preferredQualification`. Use `jobPostingStartDate`, not `createdAt` or `recruitingStartDate`.
- Search posting timestamps were milliseconds, while detail posting dates were ISO timestamps. Prefer details to avoid unit mistakes.
- Two Workday-sourced details returned `active: false` alongside `requisitionStatus.id: "OPEN"`. Do not interpret that isolated flag as a universal closed-job signal; reconcile source-specific availability semantics before enabling closure tracking.
- The India-filtered search returned zero open jobs. US/global search and details worked. Do not silently remove the user's location filter to fill results. India coverage remains unverified.
- The older Workday careers page returned HTTP 500 and its CXS search returned 422 with both tested page sizes. It is not a verified fallback here. Persisted GraphQL IDs should be configurable and monitored for changes.

## Common output mapping

| Existing `Job` field | Oracle Recruiting | Amazon | Goldman | Walmart |
|---|---|---|---|---|
| `company` | Configured company key | `amazon` | `goldman_sachs` | `walmart` |
| `job_id`, `requisition_id` | `Id` | `id_icims` | `externalSource.sourceId` | `jobId` |
| `title` | `Title` | `title` | `jobTitle` | `jobPostingTitle` |
| `description` | External description + responsibilities + qualifications | Description + both qualification sections | `descriptionHtml` | Full `jobPostingDescription`, with fallback sections |
| `job_url` | Configured public site + `/job/<Id>` | Base + `job_path` | `/roles/<sourceId>` | `/us/en/jobs/<jobId>` |
| `posted_at` | `ExternalPostedStartDate` | null: source date has no time/zone | null | `jobPostingStartDate` |
| `locations` | Primary + secondary names | Parsed `locations[]` | Formatted `locations[]` | Primary + additional locations |
| `employment_type` | `JobSchedule` | `job_schedule_type` | `jobType.description`, if present | `employmentTypes[].value` |
| `department` | `Department`, if present | null unless an actual department is supplied | `division` | null unless an actual department is supplied |
| `work_location` | `WorkplaceType` | Explicit location type, only if consistent | null | null unless explicitly supplied |
| `profession` | `JobFunction` | `job_category` | `jobFunction` | null in the proof |

Keep all other optional fields null when absent. In particular, do not infer remote work from a city, a title, or a query option. An explicit unsupported `include_remote=False` needs a documented filter policy or a clear error; silently ignoring it would violate the caller's expectations. True means remote jobs may be included, not that every job is remote.

The current model does not expose salary, source status, closing dates, date-only posting information, or a separate application link. These may justify a later schema revision, but none is needed for the existing core job display. To preserve Amazon's known posting day, a later change could add nullable `posted_on` (`YYYY-MM-DD`) with an explicit SQLite migration and response-version review. The present proof follows [the agent guide](../../AGENTS.md) and keeps `posted_at` reserved for UTC timestamps.

## Generated sample output and validation

[normalized-samples.json](normalized-samples.json) contains six independent `CrawlResult` envelopes using the actual current model, one captured job per company. Each contains `schema_version`, `company`, `status`, `jobs`, and `errors`; each saved job includes its local numeric `id` and the common fields. The file is an array of six envelopes for convenient comparison, not a new API contract.

```powershell
python ./research/company-apis/build_samples.py
```

The offline mapping proof reads [captured-fields.json](captured-fields.json), constructs real `Job` instances, saves and retrieves them using an in-memory `JobRepository`, and checks that repeated saves retain the same local identity. The output's `complete` status describes successful processing of that captured sample, not completion of a live company-wide crawl. No production database is created or modified.

Windows system curl initially failed inside the restricted execution sandbox with Schannel `SEC_E_NO_CREDENTIALS`. The same Oracle replay succeeded outside the sandbox, with TLS verification still enabled. This was an execution-environment issue; the public endpoint did not require account credentials.

For production adapters, meaningful follow-up checks are pagination without duplicates, exact search/detail identity, GraphQL/tool errors, malformed detail responses, missing optional fields, date precision, multiple locations, and remote-filter semantics. Use the captured shapes for fixtures and a small optional live smoke test rather than live-network unit tests.

## Primary sources

Requests and field names were verified against the companies' public responses and the JavaScript served by their current careers sites:

- [Oracle careers](https://careers.oracle.com/en/sites/jobsearch) — tenant and site discovery; shared Oracle Recruiting client.
- [Amazon job search](https://www.amazon.jobs/en/search) — public search endpoint and request parameters.
- [JPMorgan careers portal](https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/jobs) — current Oracle Recruiting site.
- [Goldman Sachs search](https://higher.gs.com/results) — `GetRoles`, `GetRoleById`, production GraphQL endpoint, and variables.
- [American Express careers](https://careers.americanexpress.com/en/sites/CX_1/jobs) — current tenant and site, replacing the old Eightfold route used in the initial probe.
- [Walmart search](https://careers.walmart.com/us/en/results) — persisted queries, search context, result categories, and language-code mapping.
