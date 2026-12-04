"""Run one background check at a time and persist its progress across page reloads."""

import hashlib
import json
import logging
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from .models import SearchRequest, utc_now
from .repository import JobRepository
from .service import crawl

logger = logging.getLogger(__name__)


class CheckUnavailable(Exception):
    def __init__(self, message, *, active_id=None, retry_at=None):
        super().__init__(message)
        self.active_id = active_id
        self.retry_at = retry_at


class CheckRunner:
    def __init__(self, database: str | Path, providers: dict) -> None:
        self.database = str(database)
        self.providers = providers
        self.lock = threading.Lock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="job-check")
        with JobRepository(database):
            pass
        with self._connection() as connection:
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
            connection.execute(
                "UPDATE checks SET status = 'interrupted', finished_at = ? WHERE status = 'running'", (utc_now(),),
            )

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.database, timeout=30)
        connection.row_factory = sqlite3.Row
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
                             "future": 0, "employer_updated_jobs": [], "scan_limit_reached": False, "scan_progress": None, "warnings": []}.items():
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

    def _cooldown(self, company):
        for previous in self.history(company):
            retry_at = previous.get("retry_at")
            if retry_at and datetime.fromisoformat(retry_at) > datetime.now(timezone.utc):
                return retry_at
        return None

    @staticmethod
    def _empty_summary():
        return {"checked": 0, "saved": 0, "new_job_ids": [], "saved_job_ids": [],
                "new_jobs": [], "saved_jobs": [], "errors": [], "warnings": [], "retry_at": None,
                "matched": 0, "undated": 0, "older": 0, "future": 0,
                "employer_updated_jobs": [], "scan_limit_reached": False, "scan_progress": None}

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

    def start(self, company: str, request: SearchRequest, *, companies=None, trigger="manual") -> dict:
        selected = list(self.providers) if companies is None else list(dict.fromkeys(companies))
        if company not in self.providers and company != "all":
            raise ValueError("Select a supported company.")
        if not selected or any(key not in self.providers for key in selected):
            raise ValueError("Select supported companies.")
        if companies is not None and company != "all":
            raise ValueError("Company subsets require an all-company check.")
        with self.lock:
            active = self.active()
            if active:
                raise CheckUnavailable("A check is already running. Please let it finish.", active_id=active["id"])
            retry_at = self._cooldown(company) if company != "all" else None
            if retry_at:
                raise CheckUnavailable("This company is cooling down after an upstream error. Please wait before retrying.", retry_at=retry_at)
            summary = self._empty_summary()
            if company == "all":
                summary.update(companies_done=0, companies_total=len(selected), company_results=[], current_company=None)
            check_id = self._create(company, request, summary=summary,
                                    context={"trigger": trigger, "companies": selected if company == "all" else [company]})
            try:
                if company == "all":
                    self.executor.submit(self._run_all, check_id, request, selected)
                else:
                    self.executor.submit(self._run, check_id, company, request)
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

    def _run(self, check_id, company, request, on_progress=None):
        def snapshot(result):
            return {
                **result.counts,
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
                "retry_at": (datetime.now(timezone.utc) + timedelta(seconds=result.retry_after)).isoformat()
                if result.retry_after else None,
            }

        def progress(result):
            summary = snapshot(result)
            self._update(check_id, summary)
            if on_progress:
                on_progress(self.get(check_id))

        try:
            with self.providers[company]() as crawler, JobRepository(self.database) as repository:
                search_key = self._search_key(crawler, request) if crawler.supports_search_state else None
                if search_key is not None:
                    crawler.search_state = self._load_search_state(company, search_key)
                result = crawl(crawler, repository, request,
                               on_progress=progress)
                if search_key is not None:
                    self._save_search_state(company, search_key, crawler.search_state)
                self._update(check_id, snapshot(result), result.status)
        except Exception:
            logger.exception("Background job check failed")
            previous = self.get(check_id)
            summary = {key: previous[key] for key in self._empty_summary()}
            summary["errors"].append({"company": company, "stage": "application", "job_id": None,
                                      "message": "The check stopped unexpectedly. Saved jobs are safe. See the application terminal for details."})
            self._update(check_id, summary, "partial" if summary["saved"] else "failed")
        return self.get(check_id)

    def _run_all(self, check_id, request, companies):
        outcomes = []

        def aggregate(current=None):
            rows = outcomes + ([current] if current else [])
            summary = self._empty_summary()
            for key in ("new_jobs", "saved_jobs", "new_job_ids", "saved_job_ids", "errors", "warnings", "employer_updated_jobs"):
                summary[key] = [item for row in rows for item in row[key]]
            for key in ("matched", "undated", "older", "future"):
                summary[key] = sum(row[key] for row in rows)
            summary["scan_limit_reached"] = any(row["scan_limit_reached"] for row in rows)
            summary.update(
                checked=sum(row["checked"] for row in rows), saved=sum(row["saved"] for row in rows),
                companies_done=len(outcomes), companies_total=len(companies),
                current_company=current["company"] if current else None,
                company_results=[{key: row[key] for key in ("company", "status", "checked", "saved", "errors", "warnings", "retry_at",
                                                         "matched", "undated", "older", "future", "scan_limit_reached", "scan_progress")}
                                 for row in rows],
            )
            return summary

        try:
            for company in companies:
                child_id = self._create(company, request, parent_id=check_id)
                self._update(check_id, aggregate(self.get(child_id)))
                retry_at = self._cooldown(company)
                if retry_at:
                    summary = self._empty_summary()
                    summary.update(retry_at=retry_at, errors=[{
                        "company": company, "stage": "search", "job_id": None,
                        "message": "Skipped while this company is cooling down after an upstream error. Try again after the cooldown.",
                    }])
                    self._update(child_id, summary, "failed")
                    result = self.get(child_id)
                else:
                    result = self._run(child_id, company, request,
                                       on_progress=lambda current: self._update(check_id, aggregate(current)))
                outcomes.append(result)
                self._update(check_id, aggregate())
            summary = aggregate()
            status = "complete"
            if summary["errors"]:
                status = "partial" if summary["saved"] or any(row["status"] == "complete" for row in outcomes) else "failed"
            self._update(check_id, summary, status)
        except Exception:
            logger.exception("All-company check failed")
            summary = aggregate()
            summary["errors"].append({"company": "all", "stage": "application", "job_id": None,
                                      "message": "The combined check stopped unexpectedly. Saved jobs are safe."})
            self._update(check_id, summary, "partial" if summary["saved"] else "failed")

    def close(self):
        self.executor.shutdown(wait=True)
