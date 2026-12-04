# Telegram alerts

The app supports one saved alert profile with multiple companies, one keyword expression, a location, and a per-company job limit. Edit it on `/alerts`; it is independent of the Opportunities form. New providers automatically appear in the company picker, but are only searched after selecting and saving them.

## Setup

Create a bot with [BotFather](https://core.telegram.org/bots/features#botfather), open its chat and send `/start`, then paste its token into Telegram setup. **Find my chat** reads private chat identifiers from [getUpdates](https://core.telegram.org/bots/api#getupdates); you must select your chat. It does not acknowledge or consume updates. Send `/start` again if no chat appears. Bots using webhooks or another update reader may require entering the chat ID manually; Job Scout does not change the bot's webhook configuration.

Save the token and recipient, send a test, then enable and save the schedule. For a group, add your bot and enter the group's numeric chat ID manually. Job Scout sends to exactly the configured chat ID. Message previews and delivery results appear in history. The token is write-only in the UI. On Windows the saved token is encrypted to your Windows account, so moving the database to another machine also requires configuring the token there.

Alternatively set `JOBCRAWLER_TELEGRAM_TOKEN` in the environment before launching the application. That value takes precedence over the local token file. The UI then shows that the token is managed through the environment.

## Scheduling and search behavior

The standard `python -m jobcrawler.web` launcher starts a five-second polling loop. Enabled companies become due individually, with a default 15-minute start-to-start cadence. Manual and scheduled checks use the same bounded pool and upstream rate limits. Missed intervals coalesce, and a company in cooldown remains due after deferral. The digest runs on a separate one-minute timer. The [implementation plan](parallel-crawling-plan.md) describes the dispatch rules.

The scheduler sets `SearchRequest.since_date` to yesterday in India time before each run. The window is yesterday and today, not a rolling 24 hours. Matching follows each provider's existing keyword/location behavior. The configured job limit counts attempted source IDs per company, including old or undated jobs. This bounded scan cannot guarantee discovery of every update on the source site.

First enable snapshots existing job identities and verified employer updates into the alert baseline. Those jobs do not generate an initial backlog. A later identity seen by the saved alert search can generate a new-job event. Manual company and All-company checks from Opportunities also queue eligible jobs for companies selected in the enabled alert profile. They use the manual search terms and the Telegram date window, regardless of the Opportunities date filter. CLI discoveries can qualify when a web or scheduled check later finds them. Each newer employer update can generate another event, even for a previously known job. A date first becoming available may be a newly observed employer update; changes only to the local snapshot do not qualify. Source calendar dates cannot distinguish multiple updates on one day.

Both event types require an unapplied job. Newly observed jobs qualify if an employer date is within the current window or both employer dates are unavailable. Employer-update events require a verified update in the window. Observation baselines advance even when a job is ineligible, preventing older jobs from becoming falsely new just because search settings changed. Previously unseen jobs can still qualify after expanding the search. Missing or regressed source updates never lower the observation baseline.

Pausing suspends scheduled searches and digest delivery. A check already in progress finishes and retains its observations; pending messages are revalidated on resume. Connection tests can be sent while paused. Changing the companies, keywords, location, limit, notification switches, or destination cancels unsent messages from the old settings. It does not resend successfully delivered jobs or reset the discovery baseline.

## History retention

Job Scout keeps 30 India calendar dates of crawl and Telegram delivery history, including today. It cleans up at startup and when the India date changes. A delivery expires based on when it was first created. Expired retries are cancelled, and a send already in flight can settle before retirement. The database retains the job and employer-version keys used to prevent duplicate alerts after history expires.

## Persistence and delivery

The migration adds four tables without modifying existing identities, details, check history, or applied marks:

| Table | Purpose |
| --- | --- |
| `alert_settings` | One saved profile; enabled state, next attempt, active check reference, last check/success, and Telegram cooldown |
| `alert_seen` | Jobs already observed, with a monotonic verified employer-update baseline |
| `alert_events` | Unique `(job_record_id, employer version)` entries; new/update reason, profile revision, delivery assignment, and status |
| `alert_deliveries` | Digest/test body, destination, status, attempts, next retry, sanitized error, receipt, and sent time |

Company-qualified job identities are reused. A current employer update is canonicalized into its timestamp/date version; otherwise the event uses `published`. Observation changes and event inserts commit together. The event ledger is independent of a check's transient `is_new` flag, so an application restart between snapshot saving and event processing does not lose the event.

Messages use plain text with previews disabled through [sendMessage](https://core.telegram.org/bots/api#sendmessage). Digests split below Telegram's 4096-character limit, including UTF-16 sizing for emoji. Each worker pass sends at most one message and waits five seconds between passes, below Telegram's [one-message-per-second guidance for one chat](https://core.telegram.org/bots/faq#my-bot-is-hitting-limits-how-do-i-avoid-this). No description or application credentials are included.

A known transient rejection or connection timeout retries with exponential backoff (60, 120, 240, 480 seconds), up to five total attempts. A Telegram `retry_after` can lengthen that wait and blocks other sends until the cooldown expires. Permanent failures require fixing the setup and clicking **Retry delivery**. Every attempt rechecks applied status, employer dates, profile revision, and event version; expired, applied, superseded, or cancelled jobs are dropped.

Telegram does not expose an idempotency key for `sendMessage`. A read timeout, lost response, or crash after beginning a send could mean the message arrived. These deliveries become **uncertain**, stop automatic retries, and require checking the chat before an explicit **Retry · may duplicate**. Successfully acknowledged deliveries are never retried. Delivery history is retained in SQLite; the UI shows the latest 30 messages.

## Local API

All POST endpoints require the page's `X-Local-Token`. They only run on the existing loopback server. Bot tokens are never returned.

| Endpoint | Behavior |
| --- | --- |
| `GET /api/alerts` | Saved config, scheduler state, token presence/source, current check, and last 30 deliveries |
| `POST /api/alerts` | Save settings; omitted fields keep their previous values |
| `POST /api/alerts/check` | Request an immediate check of the enabled saved profile; refuses overlapping work |
| `POST /api/alerts/test` | Queue a connection test to the saved chat, including while paused |
| `POST /api/alerts/telegram/chats` | Read private chat choices using optional `bot_token` or the saved token |
| `POST /api/alerts/deliveries/{id}/retry` | Retry failed delivery; uncertain messages require `allow_duplicate: true` |

Example settings (supply the token through the UI or environment):

```json
{
  "companies": ["microsoft", "amazon", "atlassian"],
  "query": "Software Engineer",
  "location": "india",
  "max_jobs": 25,
  "notify_new": true,
  "notify_updates": true,
  "chat_id": "123456789",
  "enabled": true
}
```

No custom date is stored in this profile: the automatic window is recalculated on every run. API/CLI one-off search behavior is unchanged. If embedding the Flask factory, use `create_app(..., start_scheduler=True)` in exactly one process; the default factory leaves its worker off for offline tests.

## Operations

Keep the app process running and the machine awake with network access. A closed browser does not stop it. Restarting the app resumes the persisted schedule and pending queue; a check interrupted by a restart is reported separately from success. The UI displays last completely successful check, latest check failures, queued deliveries, and send failures. A partial company batch can still deliver valid matches from its successful providers.

The implementation includes local scheduling, not cloud hosting or automatic operating-system startup. Keep one app process per database. Never run multiple Flask/Gunicorn workers against this scheduler. Hosting requires persistent database/secret storage and a single scheduler process; public deployment also needs authentication and a separate deployment design.

Tests use offline crawlers, a fake Telegram transport, and controlled clocks. No real Telegram message is sent during the test suite. Verify your actual bot with the explicit **Send test message** button after configuring it.
