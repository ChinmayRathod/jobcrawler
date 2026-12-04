# Recover scheduled crawl observations with their snapshots

A later crawl can overwrite the employer data needed to interpret an earlier scheduled result, and the process can exit between saving a snapshot and capturing its alert. Job Scout will persist recoverable observation data with each scheduled snapshot, tagged with its check and settings revision, and use idempotent capture followed by current eligibility checks at delivery. The scheduler will also persist due times and cooldowns so a restart preserves cadence and upstream limits.
