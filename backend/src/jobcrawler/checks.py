"""Run one background check at a time and persist its progress across page reloads."""

import hashlib
import json
import logging
import sqlite3
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from uuid import uuid4

from .dates import yesterday
from .models import SearchRequest, utc_now
from .pacing import PacedAdapter, UpstreamPacer
from .repository import JobRepository
from .service import crawl

logger = logging.getLogger(__name__)


class CheckUnavailable(Exception):
    def __init__(self, message, *, active_id=None, retry_at=None):
        super().__init__(message)
        self.active_id = active_id
        self.retry_at = retry_at


class CheckRunner:
    def __init__(self, database: str | Path, providers: dict, *, workers=4, cadence=900,
                 attempts=250, seconds=180, groups=None, provider_limits=None, clock=None) -> None:
        if min(workers, cadence, attempts, seconds) < 1:
            raise ValueError("Crawl workers, cadence, and budgets must be positive.")
        self.database = str(database)
        self.providers = providers
        self.lock = threading.Lock()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.workers = workers
        self.cadence = cadence
        self.attempts = attempts
        self.seconds = seconds
        self.provider_limits = provider_limits or {}
        self.stopped = threading.Event()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="check-coordinator")
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="company-crawl")
        self.pacer = UpstreamPacer(self._group_cooldown, self._save_group_cooldown,
                                   groups=groups, clock=self.clock)
        with JobRepository(database):
            pass
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("""CREATE TABLE IF NOT EXISTS crawl_due (
                company TEXT PRIMARY KEY, due_at TEXT NOT NULL
            )""")

            connection.execute("""CREATE TABLE IF NOT EXISTS upstream_cooldowns (
                name TEXT PRIMARY KEY, retry_at TEXT NOT NULL
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS crawl_observations (
                id INTEGER PRIMARY KEY, check_id TEXT NOT NULL, job_record_id INTEGER NOT NULL,
                revision INTEGER NOT NULL, cutoff TEXT NOT NULL, snapshot TEXT NOT NULL
            )""")
            # Additive migration: existing jobs and job_details remain unchanged.
            connection.execute("""CREATE TABLE IF NOT EXISTS checks (
                id TEXT PRIMARY KEY, company TEXT NOT NULL, parameters TEXT NOT NULL,
                status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
                summary TEXT NOT NULL, parent_id TEXT REFERENCES checks(id)
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS crawler_search_state (
                company TEXT NOT NULL, search_key TEXT NOT NULL, state TEXT NOT NULL,
                updated_at TEXT NOT NULL, PRIMARY KEY (company, search_key)
            )""")
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(checks)")}
            if "parent_id" not in columns:
                connection.execute("ALTER TABLE checks ADD COLUMN parent_id TEXT REFERENCES checks(id)")
            connection.execute("CREATE INDEX IF NOT EXISTS checks_company_time ON checks(company, started_at DESC)")
            connection.execute("CREATE INDEX IF NOT EXISTS checks_parent ON checks(parent_id)")
            connection.execute("CREATE INDEX IF NOT EXISTS observations_check ON crawl_observations(check_id)")
            recovered = connection.execute(
                "UPDATE checks SET status = 'interrupted', finished_at = ? WHERE status = 'running'", (utc_now(),),
            ).rowcount
        if recovered:
            logger.warning("checks.recovered count=%d", recovered)

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.database, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _decode(row):
        if row is None:
            return None
        value = dict(row)
        value.update(json.loads(value.pop("parameters")))
        value.update(json.loads(value.pop("summary")))
        value.setdefault("since_date", None)
        for category in ("new", "saved"):
            value.setdefault(f"{category}_jobs", [
                {"company": value["company"], "job_id": job_id}
                for job_id in value.get(f"{category}_job_ids", [])
            ])
        for key, default in {"matched": value.get("saved", 0), "undated": 0, "older": 0,
                             "future": 0, "employer_updated_jobs": [], "scan_limit_reached": False, "scan_progress": None, "warnings": [], "http_attempts": 0, "elapsed_seconds": 0}.items():
            value.setdefault(key, default)
        return value

    def get(self, check_id: str):
        with self._connection() as connection:
            return self._decode(connection.execute("SELECT * FROM checks WHERE id = ?", (check_id,)).fetchone())

    def history(self, company: str) -> list[dict]:
        with self._connection() as connection:
            where, parameters = ("parent_id IS NULL", ()) if company == "all" else ("company = ?", (company,))
            rows = connection.execute(
                f"SELECT * FROM checks WHERE {where} ORDER BY started_at DESC, rowid DESC LIMIT 20", parameters,
            ).fetchall()
            return [self._decode(row) for row in rows]

    def latest_by_company(self) -> list[dict]:
        with self._connection() as connection:
            return [self._decode(row) for row in connection.execute(
                """SELECT * FROM checks WHERE rowid IN (
                   SELECT MAX(rowid) FROM checks WHERE company != 'all' GROUP BY company)""",
            ).fetchall()]

    def active(self):
        with self._connection() as connection:
            return self._decode(connection.execute(
                "SELECT * FROM checks WHERE status = 'running' AND parent_id IS NULL LIMIT 1",
            ).fetchone())

    def diagnostics(self, scheduled):
        """Return a bounded snapshot with no search parameters or error payloads."""
        fields = ("id", "company", "status", "finished_at", "http_attempts", "elapsed_seconds")
        now = self.clock()
        with self._connection() as connection:
            connection.execute("BEGIN")
            running = [row["company"] for row in connection.execute(
                "SELECT company FROM checks WHERE status = 'running' AND company != 'all' ORDER BY rowid"
            )]
            rows = connection.execute("""SELECT id, company, status, finished_at, summary FROM checks
                WHERE status != 'running' AND company != 'all' ORDER BY rowid DESC LIMIT 25""")
            recent = []
            for row in rows:
                summary = json.loads(row["summary"])
                recent.append({key: row[key] if key in row.keys() else summary.get(key) for key in fields})
            due = dict(connection.execute("SELECT company, due_at FROM crawl_due"))
            cooldowns = dict(connection.execute("SELECT name, retry_at FROM upstream_cooldowns"))
            check_retries = {}
            for company in self.providers:
                retry = connection.execute("""SELECT MAX(json_extract(summary, '$.retry_at')) FROM (
                    SELECT summary FROM checks WHERE company = ?
                    ORDER BY started_at DESC, rowid DESC LIMIT 20
                )""", (company,)).fetchone()[0]
                if retry:
                    check_retries[company] = retry
        schedule = []
        for company in self.providers:
            retry_at = max(filter(None, (cooldowns.get(self._company_group(company)), check_retries.get(company))),
                           default=None)
            if retry_at and datetime.fromisoformat(retry_at) <= now:
                retry_at = None
            eligible_at = max(filter(None, (due.get(company), retry_at)), default=None) if company in scheduled else None
            schedule.append({"company": company, "eligible_at": eligible_at, "retry_at": retry_at})
        return {"worker_capacity": self.workers, "running": running, "recent": recent, "schedule": schedule}

    def _group_cooldown(self, group):
        with self._connection() as connection:
            row = connection.execute("SELECT retry_at FROM upstream_cooldowns WHERE name = ?", (group,)).fetchone()
        return row["retry_at"] if row else None

    def _save_group_cooldown(self, group, retry_at):
        with self._connection() as connection:
            connection.execute("""INSERT INTO upstream_cooldowns VALUES (?, ?)
                ON CONFLICT(name) DO UPDATE SET retry_at = MAX(retry_at, excluded.retry_at)""",
                (group, retry_at))

    def _company_group(self, company):
        provider = self.providers[company]
        host = getattr(provider, "HOST", None)
        if host:
            return self.pacer.group(f"https://{host}")
        for name in ("BASE_URL", "URL", "SITEMAP", "PAGE"):
            url = getattr(provider, name, None)
            if isinstance(url, str) and url:
                return self.pacer.group(url)
        return None

    def scheduled_due(self, companies, now, *, force=False):
        with self._connection() as connection:
            rows = {row["company"]: row["due_at"] for row in connection.execute("SELECT * FROM crawl_due")}
            for index, company in enumerate(companies):
                if company in rows:
                    continue
                cadence = self.provider_limits.get(company, {}).get("cadence", self.cadence)
                offset = timedelta(seconds=cadence * index / len(companies))
                connection.execute("INSERT OR IGNORE INTO crawl_due VALUES (?, ?)",
                                   (company, (now + offset).isoformat()))
            due = [(row["due_at"], row["company"]) for row in connection.execute("SELECT * FROM crawl_due")
                   if row["company"] in companies and (force or datetime.fromisoformat(row["due_at"]) <= now)]
        return [company for _, company in sorted(due)]

    def _record_start(self, company):
        cadence = self.provider_limits.get(company, {}).get("cadence", self.cadence)
        due = (self.clock() + timedelta(seconds=cadence)).isoformat()
        with self._connection() as connection:
            connection.execute("""INSERT INTO crawl_due VALUES (?, ?)
                ON CONFLICT(company) DO UPDATE SET due_at = excluded.due_at""", (company, due))

    def _cooldown(self, company):
        group = self._company_group(company)
        times = [row.get("retry_at") for row in self.history(company)]
        if group:
            times.append(self._group_cooldown(group))
        return max((value for value in times
                    if value and datetime.fromisoformat(value) > self.clock()), default=None)

    def _defer_due(self, company, retry_at):
        with self._connection() as connection:
            connection.execute("""INSERT INTO crawl_due VALUES (?, ?)
                ON CONFLICT(company) DO UPDATE SET due_at = MAX(due_at, excluded.due_at)""",
                (company, retry_at))

    @staticmethod
    def _empty_summary():
        return {"checked": 0, "saved": 0, "new_job_ids": [], "saved_job_ids": [],
                "new_jobs": [], "saved_jobs": [], "errors": [], "warnings": [], "retry_at": None,
                "matched": 0, "undated": 0, "older": 0, "future": 0,
                "employer_updated_jobs": [], "scan_limit_reached": False, "scan_progress": None,
                "http_attempts": 0, "elapsed_seconds": 0}

    def _create(self, company, request, *, parent_id=None, summary=None, context=None):
        check_id = uuid4().hex
        with self._connection() as connection:
            connection.execute(
                """INSERT INTO checks (id, company, parameters, status, started_at, summary, parent_id)
                   VALUES (?, ?, ?, 'running', ?, ?, ?)""",
                (check_id, company, json.dumps({**asdict(request), **(context or {})}), utc_now(),
                 json.dumps(summary if summary is not None else self._empty_summary()), parent_id),
            )
        return check_id

    def start(self, company: str, request: SearchRequest, *, companies=None, trigger="manual",
              revision=None, alert_companies=None) -> dict:
        selected = list(self.providers) if companies is None else list(dict.fromkeys(companies))
        if company not in self.providers and company != "all":
            raise ValueError("Select a supported company.")
        if not selected or any(key not in self.providers for key in selected):
            raise ValueError("Select supported companies.")
        if companies is not None and company != "all":
            raise ValueError("Company subsets require an all-company check.")
        with self.lock:
            if self.stopped.is_set():
                raise CheckUnavailable("The application is shutting down.")
            active = self.active()

            if active:
                child = next((item for item in active.get("company_results", [])
                              if item["company"] == company and item["status"] == "running"), None)
                raise CheckUnavailable("A check is already running. Please let it finish.",
                                       active_id=child["id"] if child else active["id"])
            retry_at = self._cooldown(company) if company != "all" else None
            if retry_at:
                raise CheckUnavailable("This company is cooling down after an upstream error. Please wait before retrying.", retry_at=retry_at)
            summary = self._empty_summary()
            if company == "all":
                summary.update(companies_done=0, companies_total=len(selected), company_results=[], current_company=None)
            check_id = self._create(company, request, summary=summary,
                                    context={"trigger": trigger, "revision": revision, "companies": selected if company == "all" else [company]})
            alert_cutoff = (request.since_date if trigger == "alerts" else None) or yesterday(self.clock())
            try:
                if company == "all":
                    logger.info("batch.started check_id=%s trigger=%s companies=%d", check_id, trigger, len(selected))
                    self.executor.submit(self._run_all, check_id, request, selected, revision,
                                         alert_companies, alert_cutoff, trigger == "alerts")
                else:
                    capture_revision = revision if alert_companies is None or company in alert_companies else None
                    self.executor.submit(self._run, check_id, company, request, capture_revision, alert_cutoff)
            except RuntimeError:
                self._update(check_id, summary, "interrupted")
                raise
            return self.get(check_id)

    def _update(self, check_id, summary, status="running"):
        with self._connection() as connection:
            connection.execute(
                "UPDATE checks SET summary = ?, status = ?, finished_at = ? WHERE id = ?",
                (json.dumps(summary), status, None if status == "running" else utc_now(), check_id),
            )
            if status == "running":
                return
            row = connection.execute("SELECT company, parent_id FROM checks WHERE id = ?", (check_id,)).fetchone()
        event = "batch.finished" if row["company"] == "all" else "crawl.finished"
        level = logging.WARNING if status != "complete" or summary["warnings"] else logging.INFO
        logger.log(
            level, "%s check_id=%s parent_id=%s company=%s status=%s checked=%d saved=%d "
            "http_attempts=%d elapsed_seconds=%.3f errors=%d warnings=%d coverage_limited=%s retry_at=%s",
            event, check_id, row["parent_id"], row["company"], status, summary["checked"], summary["saved"],
            summary["http_attempts"], summary["elapsed_seconds"], len(summary["errors"]),
            len(summary["warnings"]), summary["scan_limit_reached"], summary["retry_at"],
        )

    @staticmethod
    def _search_key(crawler, request):
        # The date cutoff and per-run budgets don't change which source candidates exist.
        runtime = {"since_date", "query", "location", "include_remote", "max_jobs", "max_scan_jobs",
                   "max_pages", "timeout", "request_delay"}
        native = {key: value for key, value in getattr(crawler, "parameters", {}).items() if key not in runtime}
        criteria = {"query": request.query.strip().casefold(), "location": request.location.strip().casefold(),
                    "include_remote": request.include_remote, "native": native}
        return hashlib.sha256(json.dumps(criteria, sort_keys=True).encode()).hexdigest()

    def _load_search_state(self, company, key):
        with self._connection() as connection:
            row = connection.execute("SELECT state FROM crawler_search_state WHERE company = ? AND search_key = ?",
                                     (company, key)).fetchone()
        return json.loads(row["state"]) if row else None

    def _save_search_state(self, company, key, state):
        if state is None:
            return
        with self._connection() as connection:
            connection.execute("""INSERT INTO crawler_search_state (company, search_key, state, updated_at)
                VALUES (?, ?, ?, ?) ON CONFLICT(company, search_key) DO UPDATE
                SET state = excluded.state, updated_at = excluded.updated_at""",
                (company, key, json.dumps(state), utc_now()))

    def _run(self, check_id, company, request, revision=None, alert_cutoff=None):
        started = monotonic()
        last_progress = None
        adapter = None

        def snapshot(result):
            return {
                **result.counts,
                "elapsed_seconds": round(monotonic() - started, 3),
                "http_attempts": adapter.attempts - adapter.remaining if adapter else 0,
                "scan_limit_reached": result.scan_limit_reached,
                "scan_progress": result.scan_progress,
                "employer_updated_jobs": [{"company": company, "job_id": saved.job.job_id}
                                          for saved in result.jobs if saved.is_employer_updated],
                "new_job_ids": [saved.job.job_id for saved in result.jobs if saved.is_new],
                "saved_job_ids": [saved.job.job_id for saved in result.saved_jobs],
                "new_jobs": [{"company": company, "job_id": saved.job.job_id} for saved in result.jobs if saved.is_new],
                "saved_jobs": [{"company": company, "job_id": saved.job.job_id} for saved in result.saved_jobs],
                "errors": [{"company": company, **asdict(error)} for error in result.errors],
                "warnings": [{"company": company, "message": message} for message in result.warnings],
                "retry_at": (self.clock() + timedelta(seconds=result.retry_after)).isoformat()
                if result.retry_after else None,
            }

        def progress(result):
            nonlocal last_progress
            now = monotonic()
            if last_progress is None or now - last_progress >= 0.25:
                self._update(check_id, snapshot(result))
                last_progress = now


        try:
            logger.info("crawl.started check_id=%s company=%s", check_id, company)
            self._record_start(company)
            with self.providers[company]() as crawler, JobRepository(
                self.database, initialize=False,
                observation=(check_id, revision, alert_cutoff or yesterday(self.clock()))
                if revision is not None else None,
            ) as repository:
                if getattr(crawler, "_owns_session", False):
                    limits = self.provider_limits.get(company, {})
                    adapter = PacedAdapter(self.pacer, self.stopped, crawler.request_delay,
                                           attempts=limits.get("attempts", self.attempts),
                                           seconds=limits.get("seconds", self.seconds))
                    for scheme in ("http://", "https://"):
                        crawler.session.adapters[scheme].close()
                        crawler.session.mount(scheme, adapter)
                    crawler.request_delay = 0
                search_key = self._search_key(crawler, request) if crawler.supports_search_state else None
                if search_key is not None:
                    crawler.search_state = self._load_search_state(company, search_key)
                result = crawl(crawler, repository, request,
                               on_progress=progress)
                if search_key is not None:
                    self._save_search_state(company, search_key, crawler.search_state)
                status = "interrupted" if self.stopped.is_set() else result.status
                self._update(check_id, snapshot(result), status)
        except Exception as exc:
            logger.error("crawl.error check_id=%s company=%s error_type=%s", check_id, company, type(exc).__name__)
            previous = self.get(check_id)
            summary = {key: previous[key] for key in self._empty_summary()}
            summary["errors"].append({"company": company, "stage": "application", "job_id": None,
                                      "message": "The check stopped unexpectedly. Saved jobs are safe. See the application terminal for details."})
            self._update(check_id, summary, "partial" if summary["saved"] else "failed")
        return self.get(check_id)

    def _run_all(self, check_id, request, companies, revision, alert_companies, alert_cutoff, scheduled):
        started = monotonic()
        children = {}
        pending = list(companies)
        running = {}
        keys = ("id", "company", "status", "checked", "saved", "errors", "warnings", "retry_at",
                "matched", "undated", "older", "future", "scan_limit_reached", "scan_progress",
                "http_attempts", "elapsed_seconds")

        def aggregate():
            rows = [self.get(children[company]) for company in companies if company in children]
            summary = self._empty_summary()
            for key in ("new_jobs", "saved_jobs", "new_job_ids", "saved_job_ids", "errors",
                        "warnings", "employer_updated_jobs"):
                summary[key] = [item for row in rows for item in row[key]]
            for key in ("checked", "saved", "matched", "undated", "older", "future", "http_attempts"):
                summary[key] = sum(row[key] for row in rows)
            active = [row["company"] for row in rows if row["status"] == "running"]
            summary.update(
                elapsed_seconds=round(monotonic() - started, 3),
                scan_limit_reached=any(row["scan_limit_reached"] for row in rows),
                companies_done=len(rows) - len(active), companies_total=len(companies),
                active_companies=active, current_company=active[0] if active else None,
                company_results=[{key: row[key] for key in keys} for row in rows],
            )
            return summary

        def fill():
            while len(running) < self.workers and not self.stopped.is_set():
                groups_in_use = {group for _, group in running.values() if group}
                candidate = next(((company, self._company_group(company)) for company in pending
                                  if self._company_group(company) not in groups_in_use), None)
                if candidate is None:
                    return
                company, group = candidate
                pending.remove(company)
                child_id = self._create(company, request, parent_id=check_id)
                children[company] = child_id
                retry_at = self._cooldown(company)
                if retry_at:
                    summary = self._empty_summary()
                    summary["retry_at"] = retry_at
                    summary["warnings"] = [{"company": company, "message": "Deferred while the upstream is cooling down."}]
                    self._update(child_id, summary, "deferred")
                    if scheduled:
                        self._defer_due(company, retry_at)
                else:
                    capture_revision = revision if alert_companies is None or company in alert_companies else None
                    future = self.pool.submit(self._run, child_id, company, request, capture_revision, alert_cutoff)
                    running[future] = (child_id, group)

        try:
            fill()
            while running:
                self._update(check_id, aggregate())
                done, _ = wait(running, timeout=0.25, return_when=FIRST_COMPLETED)
                for future in done:
                    child_id, _ = running.pop(future)
                    try:
                        future.result()
                    except Exception as exc:
                        logger.error("crawl.finalize_error check_id=%s error_type=%s", child_id, type(exc).__name__)
                        summary = self._empty_summary()
                        summary["errors"] = [{"stage": "application", "message": "Company crawl did not finalize."}]
                        self._update(child_id, summary, "failed")
                fill()
            summary = aggregate()
            outcomes = {row["status"] for row in summary["company_results"]}
            if self.stopped.is_set():
                status = "interrupted"
            elif outcomes == {"deferred"}:
                status = "deferred"
            elif summary["errors"] or "deferred" in outcomes:
                status = "partial" if summary["saved"] or "complete" in outcomes else "failed"
            else:
                status = "complete"
            self._update(check_id, summary, status)
        except Exception as exc:
            logger.error("batch.error check_id=%s error_type=%s", check_id, type(exc).__name__)
            wait(running)
            summary = aggregate()
            summary["errors"].append({"company": "all", "stage": "application", "job_id": None,
                                      "message": "The combined check stopped unexpectedly. Saved jobs are safe."})
            self._update(check_id, summary, "partial" if summary["saved"] else "failed")

    def close(self):
        self.stopped.set()
        self.executor.shutdown(wait=True)
        self.pool.shutdown(wait=True)
