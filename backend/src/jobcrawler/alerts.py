"""One saved alert search, a durable outbox, and a single local scheduling loop."""

import json
import logging
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import timedelta

from .checks import CheckUnavailable
from .dates import (activity_key, classify, employer_update_advanced, instant,
                    notification_key, now_utc, yesterday)
from .models import SearchRequest
from .providers import COMPANY_NAMES
from .telegram import TelegramClient, TelegramError
from .telegram_token import TokenStore

logger = logging.getLogger(__name__)
INTERVAL_SECONDS = 600
MAX_ATTEMPTS = 5
_SCHEMA = """
CREATE TABLE IF NOT EXISTS alert_settings (
    id INTEGER PRIMARY KEY CHECK(id = 1), config TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 1,
    initialized INTEGER NOT NULL DEFAULT 0, next_run_at TEXT,
    current_check_id TEXT, current_revision INTEGER,
    last_check_at TEXT, last_check_status TEXT, last_success_at TEXT,
    last_error TEXT, telegram_retry_at TEXT
);
CREATE TABLE IF NOT EXISTS alert_seen (
    job_record_id INTEGER PRIMARY KEY REFERENCES jobs(id),
    employer_updated_at TEXT, employer_updated_on TEXT
);
CREATE TABLE IF NOT EXISTS alert_deliveries (
    id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, chat_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'digest', status TEXT NOT NULL DEFAULT 'pending',
    body TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL, last_error TEXT, telegram_message_id INTEGER,
    created_at TEXT NOT NULL, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS alert_events (
    id INTEGER PRIMARY KEY, job_record_id INTEGER NOT NULL REFERENCES jobs(id),
    version TEXT NOT NULL, reason TEXT NOT NULL, revision INTEGER NOT NULL,
    queued_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
    delivery_id INTEGER REFERENCES alert_deliveries(id),
    UNIQUE(job_record_id, version)
);
CREATE INDEX IF NOT EXISTS alert_delivery_due ON alert_deliveries(status, next_attempt_at);
"""
_JOB = """SELECT j.id AS local_id, j.company, j.job_id, d.*, s.applied_at
          FROM jobs j JOIN job_details d ON d.job_record_id = j.id
          LEFT JOIN job_state s ON s.job_record_id = j.id"""


class AlertManager:
    def __init__(self, database, runner, *, telegram=None, tokens=None, clock=now_utc):
        self.database = str(database)
        self.runner = runner
        self.telegram = telegram or TelegramClient()
        self.tokens = tokens or TokenStore(database)
        self.clock = clock
        self.lock = threading.RLock()
        self.stopped = threading.Event()
        self.thread = None
        defaults = {"companies": [next(iter(runner.providers))], "query": "Software Engineer",
                    "location": "india", "max_jobs": 25, "notify_new": True,
                    "notify_updates": True, "chat_id": ""}
        with self.connection() as connection:
            connection.executescript(_SCHEMA)
            connection.execute("INSERT OR IGNORE INTO alert_settings(id, config) VALUES (1, ?)",
                               (json.dumps(defaults),))
            # Telegram has no idempotency key. A crash after sending cannot be retried safely.
            connection.execute("""UPDATE alert_deliveries SET status = 'uncertain',
                last_error = 'The application stopped during delivery. Check Telegram before retrying.'
                WHERE status = 'sending'""")

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.database, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _settings(connection):
        row = dict(connection.execute("SELECT * FROM alert_settings WHERE id = 1").fetchone())
        row["config"] = json.loads(row["config"])
        return row

    def status(self):
        with self.connection() as connection:
            state = self._settings(connection)
            history = [dict(row) for row in connection.execute(
                "SELECT * FROM alert_deliveries ORDER BY id DESC LIMIT 30")]
            pending = connection.execute("SELECT COUNT(*) FROM alert_deliveries WHERE status IN ('pending','retry','sending')").fetchone()[0]
        check = self.runner.get(state["current_check_id"]) if state["current_check_id"] else None
        return {**state, "enabled": bool(state["enabled"]), "history": history,
                "pending_deliveries": pending, "token_configured": bool(self.tokens.source),
                "token_source": self.tokens.source, "interval_seconds": INTERVAL_SECONDS,
                "since_date": yesterday(self.clock()), "current_check": check,
                "worker_running": self.thread is not None and self.thread.is_alive(),
                "waiting_for_check": bool(state["enabled"] and not check and self.runner.active())}

    def save(self, data):
        if not isinstance(data, dict):
            raise ValueError("Send the alert settings as a JSON object.")
        with self.lock, self.connection() as connection:
            previous = self._settings(connection)
            config = {key: data.get(key, value) for key, value in previous["config"].items()}
            companies = config["companies"]
            if (not isinstance(companies, list) or not companies or
                    any(not isinstance(key, str) or key not in self.runner.providers for key in companies)):
                raise ValueError("Choose at least one supported company.")
            config["companies"] = list(dict.fromkeys(companies))
            for key in ("query", "location"):
                if not isinstance(config[key], str) or len(config[key]) > 200:
                    raise ValueError("Keywords and location must each contain at most 200 characters.")
                config[key] = config[key].strip()
            if type(config["max_jobs"]) is not int or not 1 <= config["max_jobs"] <= 200:
                raise ValueError("Choose between 1 and 200 jobs per company.")
            enabled = data.get("enabled", bool(previous["enabled"]))
            if any(type(value) is not bool for value in (enabled, config["notify_new"], config["notify_updates"])):
                raise ValueError("Alert switches must be true or false.")
            if enabled and not (config["notify_new"] or config["notify_updates"]):
                raise ValueError("Choose new jobs, employer updates, or both.")
            if not isinstance(config["chat_id"], str) or (config["chat_id"] and not re.fullmatch(r"-?[0-9]{1,20}", config["chat_id"])):
                raise ValueError("Use the numeric Telegram chat ID.")
            token = data.get("bot_token", "")
            if not isinstance(token, str):
                raise ValueError("Enter a valid bot token.")
            if token.strip():
                self.tokens.save(token.strip())
            if enabled and (not config["chat_id"] or not self.tokens.get()):
                raise ValueError("Save a bot token and chat ID before enabling alerts.")
            changed = config != previous["config"]
            revision = previous["revision"] + int(changed)
            if changed:
                connection.execute("UPDATE alert_events SET status = 'cancelled' WHERE status = 'pending'")
                connection.execute("""UPDATE alert_deliveries SET status = 'cancelled',
                    last_error = 'Cancelled because the saved alert search or destination changed.'
                    WHERE status IN ('pending','retry','failed','uncertain')""")
            if enabled and not previous["initialized"]:
                # Existing saved jobs are the baseline, never an initial notification backlog.
                connection.execute("""INSERT OR IGNORE INTO alert_seen
                    SELECT job_record_id, employer_updated_at, employer_updated_on FROM job_details""")
            next_run = previous["next_run_at"]
            if enabled and (not previous["enabled"] or changed):
                next_run = self.clock().isoformat()
            connection.execute("""UPDATE alert_settings SET config = ?, enabled = ?, revision = ?,
                initialized = MAX(initialized, ?), next_run_at = ? WHERE id = 1""",
                (json.dumps(config), enabled, revision, enabled, next_run))
        return self.status()

    def request_check(self):
        with self.lock, self.connection() as connection:
            state = self._settings(connection)
            if not state["enabled"]:
                raise ValueError("Enable and save alerts before checking this search.")
            if state["current_check_id"] or self.runner.active():
                raise ValueError("A check is already running. Wait for it to finish.")
            connection.execute("UPDATE alert_settings SET next_run_at = ? WHERE id = 1", (self.clock().isoformat(),))

    def _capture(self, connection, check, state, now):
        config = state["config"]
        cutoff = check.get("since_date") or yesterday(now)
        for identity in check.get("saved_jobs", []):
            row = connection.execute(_JOB + " WHERE j.company = ? AND j.job_id = ?",
                                     (identity["company"], identity["job_id"])).fetchone()
            if not row or row["company"] not in config["companies"]:
                continue
            job = dict(row)
            previous = connection.execute("SELECT * FROM alert_seen WHERE job_record_id = ?", (job["local_id"],)).fetchone()
            updated = activity_key(job, "employer_updated", now=now) is not None
            advanced = updated and employer_update_advanced(dict(previous) if previous else {}, job)
            reason = "new" if previous is None else "updated" if advanced else None
            # Keep a high-water mark even when an upstream response temporarily loses dates.
            if previous is None or advanced:
                connection.execute("""INSERT INTO alert_seen VALUES (?, ?, ?)
                    ON CONFLICT(job_record_id) DO UPDATE SET
                    employer_updated_at = excluded.employer_updated_at,
                    employer_updated_on = excluded.employer_updated_on""",
                    (job["local_id"], job["employer_updated_at"] if updated else None,
                     job["employer_updated_on"] if updated else None))
            key = notification_key(job, cutoff, applied=bool(job["applied_at"]), now=now)
            if reason == "updated":
                update_only = {"employer_updated_at": job["employer_updated_at"], "employer_updated_on": job["employer_updated_on"]}
                if classify(update_only, cutoff, now=now) != "matching":
                    continue
            if not key or not reason or not config["notify_new" if reason == "new" else "notify_updates"]:
                continue
            connection.execute("""INSERT OR IGNORE INTO alert_events
                (job_record_id, version, reason, revision, queued_at) VALUES (?, ?, ?, ?, ?)""",
                (job["local_id"], key[2], reason, state["revision"], now.isoformat()))

    def _finish_check(self, state, now):
        check = self.runner.get(state["current_check_id"])
        if check and check["status"] == "running":
            return
        with self.connection() as connection:
            if check and state["current_revision"] == state["revision"]:
                self._capture(connection, check, state, now)
            status = check["status"] if check else "interrupted"
            errors = [error["message"] for error in (check or {}).get("errors", [])]
            error = "\n".join(dict.fromkeys(errors))[:2000] or ("The last check was interrupted." if status == "interrupted" else None)
            connection.execute("""UPDATE alert_settings SET current_check_id = NULL, current_revision = NULL,
                last_check_at = ?, last_check_status = ?, last_error = ?,
                last_success_at = CASE WHEN ? = 'complete' THEN ? ELSE last_success_at END WHERE id = 1""",
                (now.isoformat(), status, error, status, now.isoformat()))

    @staticmethod
    def _entry(job, reason):
        company = COMPANY_NAMES.get(job["company"], job["company"])
        title = " ".join(job["title"].split())[:180]
        posted = job["posted_at"] or job["posted_on"] or "unavailable"
        updated = job["employer_updated_at"] or job["employer_updated_on"] or "unavailable"
        url = job["job_url"]
        if not url.startswith(("https://", "http://")) or AlertManager._units(url) > 1500:
            url = "Open Job Scout to view this role."
        return f"{'NEW' if reason == 'new' else 'EMPLOYER UPDATE'} · {company}\n{title}\nPosted: {posted}\nUpdated by employer: {updated}\n{url}"

    @staticmethod
    def _header(config, now):
        query = config['query'] or 'Any role'
        location = config['location'] or 'Anywhere'
        return f"Job Scout · {query} · {location}\nEmployer activity since {yesterday(now)} (India time)\n\n"

    @staticmethod
    def _units(text):
        return len(text.encode("utf-16-le")) // 2

    def _eligible_events(self, connection, state, now, delivery_id=None):
        clause, parameters = ("e.delivery_id IS NULL", ()) if delivery_id is None else ("e.delivery_id = ?", (delivery_id,))
        events = connection.execute(f"SELECT * FROM alert_events e WHERE e.status = 'pending' AND {clause} ORDER BY e.id", parameters).fetchall()
        selected = []
        for event in events:
            row = connection.execute(_JOB + " WHERE j.id = ?", (event["job_record_id"],)).fetchone()
            job = dict(row) if row else None
            key = notification_key(job, yesterday(now), applied=bool(job["applied_at"]), now=now) if job else None
            update_recent = True
            if job and event["reason"] == "updated":
                update_recent = classify({
                    "employer_updated_at": job["employer_updated_at"], "employer_updated_on": job["employer_updated_on"],
                }, yesterday(now), now=now) == "matching"
            if not key or key[2] != event["version"] or event["revision"] != state["revision"] or not update_recent:
                connection.execute("UPDATE alert_events SET status = 'cancelled' WHERE id = ?", (event["id"],))
            else:
                selected.append((event["id"], self._entry(job, event["reason"])))
        return selected

    def _queue_digests(self, state, now):
        with self.connection() as connection:
            entries = self._eligible_events(connection, state, now)
            header = self._header(state["config"], now)
            parts, ids = [], []
            def flush():
                if not ids:
                    return
                cursor = connection.execute("""INSERT INTO alert_deliveries
                    (revision, chat_id, body, next_attempt_at, created_at) VALUES (?, ?, ?, ?, ?)""",
                    (state["revision"], state["config"]["chat_id"], header + "\n\n".join(parts), now.isoformat(), now.isoformat()))
                connection.executemany("UPDATE alert_events SET delivery_id = ? WHERE id = ?", [(cursor.lastrowid, key) for key in ids])
            for key, entry in entries:
                if self._units(header + "\n\n".join(parts + [entry])) > 3800:
                    flush()
                    parts, ids = [], []
                parts.append(entry)
                ids.append(key)
            flush()

    def _send_one(self, state, now):
        if state["telegram_retry_at"] and instant(state["telegram_retry_at"]) > now:
            return
        with self.connection() as connection:
            delivery = connection.execute("""SELECT * FROM alert_deliveries
                WHERE status IN ('pending','retry') AND next_attempt_at <= ?
                AND (? OR kind = 'test') ORDER BY id LIMIT 1""", (now.isoformat(), state["enabled"])).fetchone()
            if not delivery:
                return
            delivery = dict(delivery)
            body = delivery["body"]
            if delivery["kind"] == "digest":
                entries = self._eligible_events(connection, state, now, delivery["id"])
                header = self._header(state["config"], now)
                selected = []
                for key, entry in entries:
                    if self._units(header + "\n\n".join(selected + [entry])) > 3800:
                        connection.execute("UPDATE alert_events SET delivery_id = NULL WHERE id = ?", (key,))
                    else:
                        selected.append(entry)
                body = header + "\n\n".join(selected)
                if not selected:
                    connection.execute("UPDATE alert_deliveries SET status = 'cancelled', last_error = 'No jobs remain eligible.' WHERE id = ?", (delivery["id"],))
                    return
            connection.execute("UPDATE alert_deliveries SET status = 'sending', attempts = attempts + 1, body = ? WHERE id = ?", (body, delivery["id"]))
        try:
            token = self.tokens.get()
            if not token:
                raise ValueError("Save a Telegram bot token before retrying delivery.")
            receipt = self.telegram.send(token, delivery["chat_id"], body)
        except (TelegramError, ValueError) as exc:
            uncertain = isinstance(exc, TelegramError) and exc.uncertain
            retry = isinstance(exc, TelegramError) and exc.retryable and delivery["attempts"] + 1 < MAX_ATTEMPTS
            status = "uncertain" if uncertain else "retry" if retry else "failed"
            wait = max(min(3600, 60 * 2 ** delivery["attempts"]), getattr(exc, "retry_after", None) or 0)
            retry_at = (self.clock() + timedelta(seconds=wait)).isoformat()
            with self.connection() as connection:
                connection.execute("UPDATE alert_deliveries SET status = ?, last_error = ?, next_attempt_at = ? WHERE id = ?",
                                   (status, str(exc), retry_at, delivery["id"]))
                if getattr(exc, "retry_after", None):
                    connection.execute("UPDATE alert_settings SET telegram_retry_at = ? WHERE id = 1", (retry_at,))
            return
        with self.connection() as connection:
            connection.execute("UPDATE alert_deliveries SET status = 'sent', sent_at = ?, telegram_message_id = ?, last_error = NULL WHERE id = ?",
                               (self.clock().isoformat(), receipt, delivery["id"]))
            connection.execute("UPDATE alert_events SET status = 'sent' WHERE delivery_id = ? AND status = 'pending'", (delivery["id"],))

    def test_message(self):
        with self.lock, self.connection() as connection:
            state = self._settings(connection)
            if not self.tokens.get() or not state["config"]["chat_id"]:
                raise ValueError("Save your bot token and chat ID before sending a test.")
            existing = connection.execute("SELECT id FROM alert_deliveries WHERE kind = 'test' AND status IN ('pending','retry','sending')").fetchone()
            if existing:
                raise ValueError("A test message is already waiting for delivery.")
            now = self.clock().isoformat()
            connection.execute("""INSERT INTO alert_deliveries
                (revision, chat_id, kind, body, next_attempt_at, created_at) VALUES (?, ?, 'test', ?, ?, ?)""",
                (state["revision"], state["config"]["chat_id"], "Job Scout is connected. New matching jobs and employer updates will arrive here when alerts are enabled.", now, now))

    def retry(self, delivery_id, *, allow_duplicate=False):
        with self.lock, self.connection() as connection:
            row = connection.execute("SELECT * FROM alert_deliveries WHERE id = ?", (delivery_id,)).fetchone()
            state = self._settings(connection)
            if not row or row["status"] not in ("failed", "uncertain") or row["revision"] != state["revision"]:
                raise ValueError("Only a failed or uncertain delivery for the current settings can be retried.")
            if row["status"] == "uncertain" and allow_duplicate is not True:
                raise ValueError("Check Telegram first. Retrying an uncertain delivery may create a duplicate.")
            connection.execute("UPDATE alert_deliveries SET status = 'retry', attempts = 0, next_attempt_at = ? WHERE id = ?",
                               (self.clock().isoformat(), delivery_id))

    def tick(self):
        with self.lock:
            now = self.clock()
            with self.connection() as connection:
                state = self._settings(connection)
            if state["current_check_id"]:
                self._finish_check(state, now)
                with self.connection() as connection:
                    state = self._settings(connection)
            if state["enabled"]:
                self._queue_digests(state, now)
                if (not state["current_check_id"] and
                        (not state["next_run_at"] or instant(state["next_run_at"]) <= now)):
                    config = state["config"]
                    try:
                        check = self.runner.start("all", SearchRequest(
                            query=config["query"], location=config["location"], max_jobs=config["max_jobs"],
                            since_date=yesterday(now)), companies=config["companies"], trigger="alerts")
                    except CheckUnavailable:
                        pass  # A manual check owns the same worker; do not queue overlapping work.
                    else:
                        with self.connection() as connection:
                            connection.execute("""UPDATE alert_settings SET current_check_id = ?, current_revision = ?,
                                next_run_at = ? WHERE id = 1""", (check["id"], state["revision"],
                                (now + timedelta(seconds=INTERVAL_SECONDS)).isoformat()))
            self._send_one(state, now)

    def start(self):
        if self.thread is not None:
            return
        def run():
            while not self.stopped.is_set():
                try:
                    self.tick()
                except Exception:
                    # Do not log exception objects: HTTP URLs may contain bot secrets.
                    logger.error("Alert worker encountered an unexpected error; see Alerts status.")
                    try:
                        with self.connection() as connection:
                            connection.execute("UPDATE alert_settings SET last_error = 'The alert worker encountered an error. Restart the application if it persists.' WHERE id = 1")
                            connection.execute("UPDATE alert_deliveries SET status = 'uncertain', last_error = 'Delivery was interrupted. Check Telegram before retrying.' WHERE status = 'sending'")
                    except sqlite3.Error:
                        pass
                self.stopped.wait(5)
        self.thread = threading.Thread(target=run, name="job-alerts", daemon=True)
        self.thread.start()

    def close(self):
        self.stopped.set()
        if self.thread:
            self.thread.join(timeout=35)
        if (not self.thread or not self.thread.is_alive()) and hasattr(self.telegram, "close"):
            self.telegram.close()
