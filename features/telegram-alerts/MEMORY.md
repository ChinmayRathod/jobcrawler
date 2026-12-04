# Telegram memory

- An alert key is company, source job ID, and employer-update version. The observation baseline is monotonic even when a newer crawl temporarily loses an employer date.
- Newly observed jobs with both employer dates unavailable can qualify for a new-job alert. Preserve the existing observation baseline and delivery deduplication.
- Known transient failures can be retried. Ambiguous sends and interrupted in-flight deliveries become uncertain and require manual retry. Telegram delivery can duplicate if the original send succeeded before the failure became visible.
- Delivery history expires after 30 India calendar dates. Retired delivery IDs must never be reused, and deduplication keys remain even when delivery details are gone.
- Run one application process per database. Inject a clock and transport for offline alert tests.
