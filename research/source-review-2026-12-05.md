# Repository source review, 2026-12-05

The registry contains 22 provider keys. The original 20 have historical validation described in the [README](../README.md#tests) and the two capture sets linked from the [research index](README.md). The later Morgan Stanley and Walmart Workday entries have source implementations and registry entries. The existing historical captures do not establish live results for them.

| Open check | Source evidence |
| --- | --- |
| Confirm current Morgan Stanley and Walmart Workday field and pagination behavior | Both use the shared [Workday adapter](../backend/src/jobcrawler/crawlers/workday.py). Inspect a bounded search and detail sample when verifying either tenant. |
| Confirm installed entry points work outside the source checkout | [providers.py](../backend/src/jobcrawler/providers.py) imports Morgan Stanley using the checkout namespace. [Packaging](../backend/pyproject.toml) discovers packages under `backend/src`. |
| Confirm cross-feed identity expectations if Walmart results overlap | The two Walmart provider keys produce independent identities under the current SQLite uniqueness rule. |

This review used source and existing evidence. It ran no employer requests and sent no Telegram messages.
