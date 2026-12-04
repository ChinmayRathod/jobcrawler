# Storage memory

- Preserve local IDs through recrawls and migrations. A display requisition ID can differ from the provider's lookup ID.
- Content change, first discovery, employer update, and applied status are independent. Keep applied state in its own table.
- Filtered and capped runs cannot establish that unseen jobs are closed. Older and undated snapshots remain available in SQLite.
