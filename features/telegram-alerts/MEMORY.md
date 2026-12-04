# Telegram memory

- An alert key is company, source job ID, and employer-update version. The observation baseline is monotonic even when a newer crawl temporarily loses an employer date.
- Known transient failures can be retried. Ambiguous sends and interrupted in-flight deliveries become uncertain and require manual retry. Telegram delivery can duplicate if the original send succeeded before the failure became visible.
- Run one application process per database. Inject a clock and transport for offline alert tests.
