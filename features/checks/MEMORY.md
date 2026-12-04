# Check memory

- A completed check with zero matches is a valid outcome. Keep failures and coverage warnings visible independently.
- Meta's cutoff and per-run budget can change without discarding continuation. Snapshot persistence precedes saving continuation, so interrupted work can be replayed.
- CLI invokes the shared crawl service directly. Web check history, cooldowns, and Meta continuation belong to CheckRunner.
