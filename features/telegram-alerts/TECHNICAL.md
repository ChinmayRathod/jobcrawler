# Scheduled checks and Telegram alerts

[AlertManager](../../backend/src/jobcrawler/alerts.py) uses the shared CheckRunner and computes yesterday in India time at the start of each scheduled run. It uses `alert_settings` for scheduling and revisions, `alert_seen` for employer-update observations, `alert_events` for versioned job events, and `alert_deliveries` for delivery state. It baselines saved jobs on first enable and revalidates applied state, employer dates and settings before sending.

[telegram.py](../../backend/src/jobcrawler/telegram.py) owns transport and sanitized failures. [telegram_token.py](../../backend/src/jobcrawler/telegram_token.py) uses a Windows DPAPI-protected local token file or an environment override. See the [setup and operations guide](../../docs/telegram-alerts.md) and [alert tests](../../backend/tests/test_alerts.py).
