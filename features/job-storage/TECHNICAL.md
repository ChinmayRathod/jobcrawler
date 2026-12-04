# SQLite storage and application tracking

[JobRepository](../../backend/src/jobcrawler/repository.py) stores identity in `jobs`, the current normalized snapshot in `job_details`, and user application state in `job_state`. The unique key is `(company, job_id)`, where `job_id` comes from the provider. The local integer key anchors details and state. A detail save writes identity and snapshot in one transaction.

`SavedJob.is_new` reports a first identity insert. Local `updated_at`, shown as **Updated here**, changes for first saves and core content changes. Application marks are set through the local web API and can be undone from Applied. Recrawls preserve them. Snapshot migrations add columns to existing databases. See [repository tests](../../backend/tests/test_repository.py).
