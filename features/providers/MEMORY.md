# Provider memory

- Repository identity stays qualified by company. In particular, the keys `walmart` and `walmart_workday` create independent records even if the same vacancy appears in both feeds.
- Oracle count-overrun tolerance is provider-specific. Repeated pages and empty initial pages with positive totals are error cases. Meta's candidate cap produces a coverage warning.
- Goldman's fallback stays limited to its known Oracle Recruiting tenant and a matching source ID.
- The [research inventory](../../research/README.md) covers the original 20 integrations, including Microsoft evidence linked from the root README. This review obtained no live evidence for Morgan Stanley or Walmart Workday.
- Morgan Stanley currently imports through `backend.src.jobcrawler` in the registry. Verify imports from outside the checkout when working on package installation or entry points.
