# Share upstream limits and capture alerts per company

Job Scout applies HTTP attempt budgets and cooldowns to upstream rate-limit groups, using the destination host by default and allowing explicit grouping for shared quotas. A rate-limited crawl releases its worker and retains saved results. A batch may close with a deferred company that remains due independently.

Scheduled crawl results become eligible for Telegram capture when each company finishes. The digest is timed independently so a slow or deferred provider cannot delay other companies' candidates.
