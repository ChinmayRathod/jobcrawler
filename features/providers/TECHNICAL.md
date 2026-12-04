# Provider integrations

[providers.py](../../backend/src/jobcrawler/providers.py) supplies adapter classes and display names to the CLI and web app. Each adapter implements [JobCrawler](../../backend/src/jobcrawler/crawlers/base.py). Search yields string source IDs, and detail fetches return normalized [Job](../../backend/src/jobcrawler/models.py) objects. Shared protocol clients live alongside provider-owned defaults under [crawlers](../../backend/src/jobcrawler/crawlers/). The [parameter guide](../../docs/crawler-parameters.md) describes the merge order and native inputs.

The registry has 22 entries. Morgan Stanley and Walmart Workday use the shared Workday adapter. The original Walmart integration remains a separate entry with a different source identity. The alternate Airbnb module is present with its registration commented out.

Keep search and detail fixtures in [provider tests](../../backend/tests/test_providers.py), [expanded provider tests](../../backend/tests/test_expanded_providers.py), or [Microsoft tests](../../backend/tests/test_microsoft.py). Exercise identity mapping, pagination and duplicate results, malformed data, and failure behavior.
