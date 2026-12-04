# Employer dates

[dates.py](../../backend/src/jobcrawler/dates.py) owns classification, activity sorting, update comparisons, and notification keys. Verified source instants use timestamp fields. Verified calendar dates use `posted_on` or `employer_updated_on`. The inclusive cutoff matches current posting or employer update dates in India time, preserving date-only precision. Missing verified dates use the undated bucket when a cutoff is active.

The crawl service saves snapshots before classifying them. The workspace applies the same rules to saved opportunities, while Applied history is independent of that cutoff. See the [field reference](../../docs/employer-dates.md) and [date tests](../../backend/tests/test_dates.py).
