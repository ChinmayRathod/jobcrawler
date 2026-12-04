# Thirteen additional public careers sources

Verified on **2026-09-22**. The adapters for all thirteen companies completed a small live search/detail crawl into an in-memory database. Exact IDs, titles, description lengths, locations, timestamps, and limitations are recorded in [verification.json](verification.json). [requests.json](requests.json) records the public URLs, request methods, and small example request bodies. Saved example job IDs may expire.

| Company / CLI key | Public careers source | Adapter and protocol |
| --- | --- | --- |
| Visa / `visa` | [Visa careers](https://visa.wd5.myworkdayjobs.com/Visa) | [visa.py](../../backend/src/jobcrawler/crawlers/visa.py), Workday CXS |
| Adobe / `adobe` | [Adobe careers](https://careers.adobe.com/us/en/search-results) | [adobe.py](../../backend/src/jobcrawler/crawlers/adobe.py), Workday CXS |
| Atlassian / `atlassian` | [Atlassian listings](https://www.atlassian.com/endpoint/careers/listings) | [atlassian.py](../../backend/src/jobcrawler/crawlers/atlassian.py), complete JSON feed |
| Uber / `uber` | [Uber careers](https://jobs.uber.com/en/) | [uber.py](../../backend/src/jobcrawler/crawlers/uber.py), Oracle Recruiting |
| ServiceNow / `servicenow` | [ServiceNow postings](https://api.smartrecruiters.com/v1/companies/ServiceNow/postings?limit=2) | [servicenow.py](../../backend/src/jobcrawler/crawlers/servicenow.py), SmartRecruiters |
| Meta / `meta` | [Meta jobs sitemap](https://www.metacareers.com/jobsearch/sitemap.xml) | [meta.py](../../backend/src/jobcrawler/crawlers/meta.py), sitemap and JobPosting JSON-LD |
| Wells Fargo / `wells_fargo` | [Wells Fargo careers](https://www.wellsfargojobs.com/en/jobs/) | [wells_fargo.py](../../backend/src/jobcrawler/crawlers/wells_fargo.py), Workday CXS |
| Rippling / `rippling` | [Rippling open roles](https://www.rippling.com/careers/open-roles) | [rippling.py](../../backend/src/jobcrawler/crawlers/rippling.py), public Algolia search and ATS page data |
| Mastercard / `mastercard` | [Mastercard careers](https://careers.mastercard.com/us/en/search-results) | [mastercard.py](../../backend/src/jobcrawler/crawlers/mastercard.py), Workday CXS |
| Netflix / `netflix` | [Netflix careers](https://explore.jobs.netflix.net/careers) | [netflix.py](../../backend/src/jobcrawler/crawlers/netflix.py), Eightfold apply/v2 |
| eBay / `ebay` | [eBay careers](https://jobs.ebayinc.com/us/en/search-results) | [ebay.py](../../backend/src/jobcrawler/crawlers/ebay.py), Workday CXS |
| Stripe / `stripe` | [Stripe public board](https://boards-api.greenhouse.io/v1/boards/stripe/jobs) | [stripe.py](../../backend/src/jobcrawler/crawlers/stripe.py), Greenhouse Job Board API |
| Airbnb / `airbnb` | [Airbnb public board](https://boards-api.greenhouse.io/v1/boards/airbnb/jobs) | [airbnb.py](../../backend/src/jobcrawler/crawlers/airbnb.py), Greenhouse Job Board API |

All adapters implement `search()` and `fetch_job()` and return the existing `Job` model. They are registered in `providers.py`, so the UI, CLI, storage, partial-failure reporting, and output schema remain shared. No package dependency or database migration was added for these adapters.

## Edit parameters and run

Each company module has its own `PARAMETERS` block. Defaults are `query="Software Engineer"`, `location="india"`, `max_jobs=25`, `max_pages=100`, and `timeout=30`. Delay is 0.25 seconds, or 0.5 for Meta. You can also use JSON overrides:

```powershell
.\.venv\Scripts\python.exe -m jobcrawler --company visa --show-params
.\.venv\Scripts\python.exe -m jobcrawler --company adobe --params-file docs/experiment.example.json --max-jobs 3
.\.venv\Scripts\python.exe -m jobcrawler --company rippling --query "Software Engineer" --location india --max-jobs 3
```

Precedence remains **module defaults < JSON parameter file < explicit CLI flags**. Restart the UI server after editing defaults. Switching companies loads that company's common search defaults; saved form preferences are restored when the browser reloads. `include_remote` must remain true for these sources because remote exclusion has not been verified. Source-specific remote filters can be explored through native parameters.

| Source | Native editable parameters | Query/location behavior |
| --- | --- | --- |
| Workday companies | `search_params.limit` (1–20), `offset`, `appliedFacets`; `detail_params` | Native keyword search; common location resolves real country or location facet IDs from the tenant. |
| Uber | `search_params.limit`, `offset`, `sortBy`; additional Oracle finder fields | Same protocol and finder delimiter rules as Oracle/JPMorgan/Amex. |
| ServiceNow | `search_params.limit`, `offset`, `city`, `region`, `department`, custom fields; `country_codes` | Common location accepts a configured country or ISO2 code. For a city, use an empty common location and native `city`. |
| Netflix | `search_params.num`, `start`; `detail_params.hl` | Native keyword/location matching can match description text, not just job titles. |
| Rippling | `search_params.hitsPerPage`, `page`, `facetFilters` | Native search; common location resolves matching `locationNames` facets. Page number is zero-based. |
| Stripe / Airbnb | `search_params`, `detail_params`, `location_aliases` | Fetch the complete board once, then apply case-insensitive title and location substring filters locally. |
| Atlassian | `search_params` | Complete feed with full descriptions; local case-insensitive title/location substring filters. No separate detail request or page-size control. |
| Meta | `max_scan_jobs` (50), `start_index` (0), `country_names`, `search_params`, `detail_params` | Download sitemap, then read a bounded number of job pages and filter title/location locally. |

Static full feeds have no server-side pagination. Their `max_jobs` limits matched jobs, not the size of the initial response. `max_pages` applies to paginated APIs. The general [parameter guide](../../docs/crawler-parameters.md) explains common fields, runtime overrides, and Python usage.

## Workday: Visa, Adobe, Wells Fargo, Mastercard, eBay

Search is `POST /wday/cxs/{tenant}/{site}/jobs` with JSON `searchText`, `appliedFacets`, `limit`, and `offset`. The response contains `jobPostings`, `total`, and nested `facets`. Detail is `GET /wday/cxs/{tenant}/{site}{externalPath}`, where `externalPath` comes from a listing.

| Company | Host | Tenant | Site |
| --- | --- | --- | --- |
| Visa | `visa.wd5.myworkdayjobs.com` | `visa` | `Visa` |
| Adobe | `adobe.wd5.myworkdayjobs.com` | `adobe` | `external_experienced` |
| Wells Fargo | `wf.wd1.myworkdayjobs.com` | `wf` | `WellsFargoJobs` |
| Mastercard | `mastercard.wd1.myworkdayjobs.com` | `mastercard` | `CorporateCareers` |
| eBay | `ebay.wd5.myworkdayjobs.com` | `ebay` | `apply` |

The company careers pages link to these Workday postings. The shared implementation is [workday.py](../../backend/src/jobcrawler/crawlers/workday.py). The first `bulletFields` value and detail `jobReqId` identify the public requisition. The detail `id` is an internal identifier and is not used as the common job ID.

Country facets can be nested below `locationMainGroup`; eBay uses `Location_Country` while other tenants use `locationCountry`. Mastercard's observed response supplied location facets instead, so the adapter resolves locations such as `Pune, India`. Native facet IDs are discovered from each response rather than copied between tenants. An unmatched location produces no matches. Leave the common location empty to control `appliedFacets` yourself.

The detail response's `jobPostingInfo` supplies `title`, `jobDescription`, `location`, `additionalLocations`, `country`, `timeType`, `remoteType`, and `externalUrl`. `startDate` is date-only and is not converted into a guessed UTC timestamp. Closed/unpublished details are rejected when their explicit flags are false.

## Uber

The current website exposes Oracle Recruiting tenant `iaziqy.fa.ocs.oraclecloud.com`, site `UberCareers`. The adapter reuses [oracle_recruiting.py](../../backend/src/jobcrawler/crawlers/oracle_recruiting.py), including pagination and expanded descriptions. This replaces assumptions based on older Uber careers endpoints. The public Oracle `Id` is used for detail lookup and job identity.

```powershell
curl.exe --get 'https://iaziqy.fa.ocs.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions' --data-urlencode 'onlyData=true' --data-urlencode 'expand=requisitionList' --data-urlencode 'finder=findReqs;siteNumber=UberCareers,keyword=software,location=India,limit=2,offset=0,sortBy=POSTING_DATES_DESC'
```

## ServiceNow

The [SmartRecruiters Posting API](https://developers.smartrecruiters.com/docs/endpoints) supports public search and details. Use `q`, `country`, `limit`, and `offset`; listing IDs are posting IDs and differ from both the UUID and displayed `refNumber`. Expanded `jobAd.sections` supply company description, job description, qualifications, and additional information. `releasedDate` has a timezone and is normalized to UTC.

```powershell
curl.exe --get 'https://api.smartrecruiters.com/v1/companies/ServiceNow/postings' --data-urlencode 'q=software' --data-urlencode 'country=in' --data-urlencode 'limit=2' --data-urlencode 'offset=0'
```

## Stripe and Airbnb

The [Greenhouse Job Board API](https://docs.greenhouse.io/job-board.html) exposes published job posts through unauthenticated GET requests. List `/v1/boards/{board}/jobs`, then retrieve `/jobs/{id}` for details. The board names are `stripe` and `airbnb`.

Use the public post `id`, not `internal_job_id`. Prospect posts whose internal ID is null are excluded. The complete-feed count in `meta.total` is checked so a changed/truncated response cannot silently appear complete. Descriptions contain entity-encoded HTML, which is decoded before HTML-to-text conversion. `first_published` supplies the posting time; `updated_at` is not substituted for it.

Location strings sometimes contain only a city. The explicit, editable `location_aliases["india"]` includes Bengaluru/Bangalore and other Indian city names; this is a text-filter convenience, not exhaustive geographic inference. Department and workplace metadata are mapped only when supplied. Application questions and compliance metadata are ignored.

```powershell
curl.exe 'https://boards-api.greenhouse.io/v1/boards/stripe/jobs'
curl.exe 'https://boards-api.greenhouse.io/v1/boards/airbnb/jobs'
```

## Atlassian

`GET https://www.atlassian.com/endpoint/careers/listings` returns a complete JSON array with `id`, `title`, `locations`, `category`, `overview`, `responsibilities`, `qualifications`, `compensation`, and `portalJobPost`. The adapter caches this snapshot for detail lookup, includes all four description sections, and supports the observed global, APAC, Americas, and campus portal hosts. `portalJobPost.updatedDate` is an update value without a timezone; it is not a posting timestamp.

```powershell
curl.exe 'https://www.atlassian.com/endpoint/careers/listings'
```

## Netflix

Netflix uses `GET /api/apply/v2/jobs` and `/api/apply/v2/jobs/{id}` on `explore.jobs.netflix.net`, with `domain=netflix.com`. The Microsoft-style `pcsx` endpoint returned 403 with a feature-not-enabled response and is not used.

Search uses `query`, `location`, `start`, and `num`, returning `positions` and `count`. Details contain `job_description`, `locations`, `department`, `display_job_id`, and `canonicalPositionUrl`. Public position ID and displayed requisition number remain separate. Private positions are rejected. `t_create` and `t_update` were not verified as employer posting dates, so `posted_at` remains null.

```powershell
curl.exe --get 'https://explore.jobs.netflix.net/api/apply/v2/jobs' --data-urlencode 'domain=netflix.com' --data-urlencode 'query=software' --data-urlencode 'location=India' --data-urlencode 'num=2' --data-urlencode 'start=0'
```

## Rippling

The open-roles page embeds the careers index name in `__NEXT_DATA__`. Its same-origin `_app` JavaScript exposes the browser's public Algolia search-only configuration. The adapter discovers that configuration at runtime, keeps it in memory, and calls `/1/indexes/{index}/query`. No key is stored in source files or research captures.

Search supports `query`, `hitsPerPage`, zero-based `page`, and `facetFilters`. The adapter resolves the common location against returned `locationNames` facets. Algolia `objectID` identifies a job/location combination; the stable public `jobId` is the UUID used to deduplicate jobs.

Details come from `https://ats.rippling.com/rippling/jobs/{jobId}`. The embedded `props.pageProps.apiData.jobPost` contains company/role descriptions, work locations, department, employment type, and public URL. Application form definitions are ignored. `createdOn` is not assumed to be the publication time. If the page or bootstrap script changes, the adapter reports an explicit error instead of storing an error page.

Use the normal crawler for replay so configuration is refreshed automatically:

```powershell
.\.venv\Scripts\python.exe -m jobcrawler --company rippling --query software --max-jobs 2
```

## Meta

The current frontend declares public job-search GraphQL operations, but the anonymous requests tested returned HTML errors. The implemented adapter uses the public [jobs sitemap](https://www.metacareers.com/jobsearch/sitemap.xml) and the `JobPosting` JSON-LD on `/profile/job_details/{id}/` pages. No GraphQL document IDs, anonymous session tokens, or browser cookies are needed.

The sitemap contains IDs but no titles or locations. Filtering therefore reads individual pages. `max_scan_jobs` bounds candidate pages independently of `max_jobs`. Reaching either budget records limited coverage instead of a search failure, even when no matches occur in that slice. `scan_progress` reports examined, total, and remaining candidates plus the budget. HTTP, malformed-page, and sitemap errors still fail explicitly.

The UI and scheduler persist provider-owned scan state per company, keywords, location, remote setting, and native parameters. A queue of remaining IDs survives restarts and sitemap reordering; removed IDs drop out, and newly appearing IDs are examined first. Completed passes cycle again to refresh existing jobs. Date cutoffs and job limits do not reset this progress. Rate limits and HTTP 503 responses retain the current candidate for retry; other failed pages are reported and left for the next full pass so one stale page cannot permanently block progress. Saved snapshots are committed before continuation state advances in SQLite.

For standalone CLI experiments, `start_index` still selects an explicit sitemap slice. CLI runs do not automatically reuse the UI's continuation state.

Details include responsibilities, qualifications, locations, employment type, and timezone-aware `datePosted`. Expired posts and mismatched canonical URLs are rejected. Dates from sitemap `lastmod` are never used as posting dates. Matched detail pages are cached so the service does not fetch them twice.

```powershell
curl.exe 'https://www.metacareers.com/jobsearch/sitemap.xml'
# Use an ID from the sitemap for a detail page, then read its JobPosting JSON-LD.
```

For a small Meta experiment, use this JSON with `--params-file`:

```json
{"query":"Software Engineer","location":"","max_jobs":2,"max_scan_jobs":10,"start_index":0}
```

## Validation scope

The offline suite covers synthetic mapping fixtures, public versus internal identities, regional URLs, native and local filters, duplicate pages, missing data, malformed HTML/JSON/XML, closed/private jobs, Meta scan exhaustion and resume, Rippling bootstrap changes, partial persistence, and parameter isolation. Small live checks retrieved one job per new company. Additional second-page checks covered all Workday tenants, ServiceNow, Netflix, and Rippling. Full-board feeds were checked against their complete-response contracts. No bulk crawl was needed, and no existing user database was modified.
