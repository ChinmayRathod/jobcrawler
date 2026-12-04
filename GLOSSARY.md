# Job Scout glossary

Job Scout crawls employer career sites and tracks opportunities and applications.

## Crawl scheduling

**Company crawl**

One search and its associated job detail retrieval for a single registered provider and search request.

**Crawl cadence**

The minimum interval between starts of two consecutive **Company crawls** for the same provider. An eligible manual start counts toward the interval.

**Pending crawl**

A **Company crawl** awaiting its turn. Multiple missed scheduled occurrences for the same provider count as one **Pending crawl**.

**Overdue crawl**

A **Pending crawl** whose scheduled due time has passed and which has yet to start.

**Crawl budget**

The job, page, outbound request attempt, and elapsed-time limits for one **Company crawl**.

**Upstream rate-limit group**

A set of career-site destinations that share one request allowance and cooldown.

**Deferred crawl**

A scheduled **Company crawl** recorded as waiting for an **Upstream rate-limit group** to become eligible. The next eligible attempt remains pending after the originating check closes.
