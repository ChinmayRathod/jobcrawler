# Employer dates

A cutoff is inclusive: a job matches when either a verified posting date or a verified employer update is on or after `since_date`. Timestamp comparisons use Asia/Kolkata (UTC+05:30); date-only fields retain the employer's calendar date. Future timestamps and dates do not qualify. No local timestamp participates.

## Common fields and mappings

| Providers | Posting field | Employer update field |
| --- | --- | --- |
| Microsoft | `posted_at` from `postedTs` | Unknown |
| Oracle, JPMorgan, Amex, Uber | `posted_at` from `ExternalPostedStartDate` | Unknown |
| Walmart | `posted_at` from `jobPostingStartDate` | Unknown |
| Workday (Visa, Adobe, Wells Fargo, Mastercard, eBay, Morgan Stanley, Walmart Workday) | `posted_on` from detail `startDate` | Unknown |
| ServiceNow | `posted_at` from `releasedDate` | Unknown |
| Meta | `posted_at` from JobPosting `datePosted` | Unknown; sitemap `lastmod` is not used |
| Amazon | `posted_on` from `posted_date` | Unknown |
| Visa, Adobe, Wells Fargo, Mastercard, eBay | `posted_on` from Workday `startDate` | Unknown |
| Stripe, Airbnb | `posted_at` from `first_published` | `employer_updated_at` from `updated_at` |
| Atlassian | Unknown | `employer_updated_on` from `portalJobPost.updatedDate` |
| Goldman Sachs | Unknown in GraphQL; `ExternalPostedStartDate` as `posted_at` when recovering missing details from its linked Oracle Recruiting tenant | Unknown |
| Netflix, Rippling | Unknown | Unknown; internal record timestamps are not used |

Unknown fields are null. Date-only values have no inferred time or timezone. In sorting, date-only values precede known instants on the same India calendar day; this ordering convention is not stored as an employer timestamp. The UI explicitly labels local content changes as **Updated here**.

Small live checks on 2026-09-22 confirmed the changed mappings for Amazon, Visa (Workday), Stripe, Airbnb, and Atlassian, one job each. Offline fixtures cover all shared protocol families.

## Requests and results

- CLI: `python -m jobcrawler --company amazon --since-date 2026-09-21 --max-jobs 25`
- Python: `SearchRequest(since_date="2026-09-21")`, passed to the shared `crawl()` service.
- Start a UI check: `POST /api/checks` with `company` and optional `since_date` in the JSON body, plus the existing local action token.
- Browse: `GET /api/workspace?company=all&since_date=2026-09-21&sort=employer_activity_desc`.
- Omit the date to preserve unfiltered API/CLI behavior. Clear the UI date to show all saved opportunities. A configured crawler default can be overridden in Python by passing an explicit `SearchRequest`.

Schema version 1.1 retains existing job fields and adds the three employer-date fields. CLI `jobs` contains matches, `undated_jobs` contains unverified dates, and `counts` reports checked, saved, matched, older, undated, and future. Every fetched snapshot remains saved. Errors still distinguish partial results from an unsuccessful request; no matches after filtering is not an upstream error.

The UI workspace returns separate `jobs` and `undated_jobs` arrays when a cutoff is active. New-job counts include only matching, unapplied jobs. The Applied page ignores the Opportunities cutoff. Changing a filter never deletes older records. Existing date values missing from the database populate on future crawls, not from invented backfills.

Limits count IDs attempted, including older/undated jobs and failed detail calls. `scan_limit_reached` means a job or candidate cap was reached, not proof that more matching jobs exist. Meta additionally reports `scan_progress` and its UI/backend checks continue the remaining sitemap candidates on the next run, retaining progress when yesterday's cutoff advances. No adapter stops at the first older posting, and no posting-only native filter is used to discard potentially recent employer updates. The UI date filter applies immediately to the saved collection; each historical check retains the cutoff it ran with.

## Automation integration

The optional [Telegram alert scheduler](telegram-alerts.md) uses these shared rules. Alerts remain paused until configured and enabled.

Call `dates.yesterday()` at the beginning of each scheduled run; it returns yesterday in India time even across midnight, month, and year boundaries. Pass that value through `SearchRequest.since_date`.

`SavedJob.is_new` remains first identity insertion. `SavedJob.is_employer_updated` compares the previous snapshot's employer update against the fetched snapshot; local fetches and identical source timestamps do not set it. An update first becoming available counts as a newly observed source update. Date-only sources cannot distinguish multiple updates on one day.

`dates.notification_key(job, since_date, applied=...)` returns no key for applied jobs or jobs with known dates outside the window. Telegram opts into undated keys for new-job alerts. Otherwise it returns `(company, job_id, employer_update_version)`; jobs without a current employer update use a stable `published` marker. Equivalent timestamp offsets normalize to the same version.

The Telegram sender persists pending delivery records and successful keys, rechecks application state before delivery, and retries known transient failures. Ambiguous sends require a manual retry. Never use only the latest check summary as a delivery ledger: doing so could repeat or lose alerts after restarts. Persisted keys prevent repeats even if an upstream update field disappears and later returns. Keep existing saved jobs as the notification baseline when automation is first enabled.
