"""SQLite persistence, independent of any provider or HTTP library."""

import json
import sqlite3
from dataclasses import fields
from pathlib import Path

from .models import Job, SavedJob, utc_now
from .dates import activity_key, employer_update_advanced

_DETAIL_COLUMNS = tuple(field.name for field in fields(Job) if field.name not in {"company", "job_id"})
_JSON_COLUMNS = {"locations", "insight_skills", "insight_titles"}
_CONTENT_COLUMNS = tuple(column for column in _DETAIL_COLUMNS
                         if column not in {"fetched_at", "insight_skills", "insight_titles"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    company TEXT NOT NULL,
    job_id TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    UNIQUE (company, job_id)
);

CREATE TABLE IF NOT EXISTS job_details (
    job_record_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    job_url TEXT NOT NULL,
    requisition_id TEXT,
    posted_at TEXT,
    posted_on TEXT,
    employer_updated_at TEXT,
    employer_updated_on TEXT,
    locations TEXT NOT NULL,
    department TEXT,
    work_site TEXT,
    work_location TEXT,
    employment_type TEXT,
    role_type TEXT,
    profession TEXT,
    discipline TEXT,
    travel TEXT,
    insight_skills TEXT,
    insight_titles TEXT,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job_state (
    job_record_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    applied_at TEXT,
    content_updated_at TEXT
);
"""


class JobRepository:
    def __init__(self, path: str | Path = "data/jobs.sqlite3", *, initialize=True, observation=None) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(path), timeout=30)
        self.connection.row_factory = sqlite3.Row
        self.observation = observation
        try:
            self.connection.execute("PRAGMA foreign_keys = ON")
            if not initialize:
                return
            self.connection.executescript(_SCHEMA)
            columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(job_details)")}
            with self.connection:
                for column in ("employer_updated_at", "posted_on", "employer_updated_on"):
                    if column not in columns:
                        self.connection.execute(f"ALTER TABLE job_details ADD COLUMN {column} TEXT")
        except sqlite3.Error:
            self.connection.close()
            raise

    def save(self, job: Job) -> SavedJob:
        """Atomically upsert both rows, retaining the same local identity on refresh."""
        values = job.to_dict()
        for column in _JSON_COLUMNS:
            if values[column] is not None:
                values[column] = json.dumps(values[column], ensure_ascii=False)
        # Column identifiers come from our dataclass, never from caller input.
        columns = ", ".join(_DETAIL_COLUMNS)
        placeholders = ", ".join(f":{column}" for column in _DETAIL_COLUMNS)
        assignments = ", ".join(f"{column} = excluded.{column}" for column in _DETAIL_COLUMNS)
        with self.connection:
            inserted = self.connection.execute(
                """INSERT INTO jobs (company, job_id, first_seen_at, last_seen_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(company, job_id) DO NOTHING""",
                (job.company, job.job_id, job.fetched_at, job.fetched_at),
            )
            is_new = inserted.rowcount == 1
            if not is_new:
                self.connection.execute(
                    "UPDATE jobs SET last_seen_at = ? WHERE company = ? AND job_id = ?",
                    (job.fetched_at, job.company, job.job_id),
                )
            row = self.connection.execute(
                "SELECT id FROM jobs WHERE company = ? AND job_id = ?", (job.company, job.job_id),
            ).fetchone()
            local_id = row["id"]
            previous = self.connection.execute(
                f"SELECT {', '.join(_CONTENT_COLUMNS)} FROM job_details WHERE job_record_id = ?", (local_id,),
            ).fetchone()
            changed = previous is None or any(previous[column] != values[column] for column in _CONTENT_COLUMNS)
            employer_updated = previous is not None and employer_update_advanced(dict(previous), job)
            self.connection.execute(
                f"""INSERT INTO job_details (job_record_id, {columns})
                    VALUES (:job_record_id, {placeholders})
                    ON CONFLICT(job_record_id) DO UPDATE SET {assignments}""",
                {"job_record_id": local_id, **values},
            )
            if changed:
                self.connection.execute(
                    """INSERT INTO job_state (job_record_id, content_updated_at) VALUES (?, ?)
                       ON CONFLICT(job_record_id) DO UPDATE SET content_updated_at = excluded.content_updated_at""",
                    (local_id, job.fetched_at),
                )
            if self.observation:
                check_id, revision, cutoff = self.observation
                self.connection.execute("""INSERT INTO crawl_observations
                    (check_id, job_record_id, revision, cutoff, snapshot) VALUES (?, ?, ?, ?, ?)""",
                    (check_id, local_id, revision, cutoff, json.dumps(job.to_dict())))
        return SavedJob(id=local_id, job=job, is_new=is_new, is_employer_updated=employer_updated)

    def list_jobs(self, company: str | None = None, *, applied: bool | None = False,
                  sort: str = "posted_desc") -> list[dict]:
        """Return lightweight rows for browsing; fetch full descriptions on demand."""
        orders = {
            "employer_activity_desc": "j.id DESC",
            "employer_updated_desc": "j.id DESC",
            "employer_updated_asc": "j.id DESC",
            "posted_desc": "d.posted_at IS NULL, julianday(d.posted_at) DESC",
            "posted_asc": "d.posted_at IS NULL, julianday(d.posted_at) ASC",
            "updated_desc": "julianday(COALESCE(s.content_updated_at, j.first_seen_at)) DESC",
            "updated_asc": "julianday(COALESCE(s.content_updated_at, j.first_seen_at)) ASC",
            "applied_desc": "s.applied_at IS NULL, julianday(s.applied_at) DESC",
            "new_first": "d.posted_at IS NULL, julianday(d.posted_at) DESC",
        }
        if sort not in orders:
            raise ValueError("Choose a supported job sort order.")
        clauses, parameters = [], []
        if company is not None:
            clauses.append("j.company = ?")
            parameters.append(company)
        if applied is not None:
            clauses.append("s.applied_at IS NOT NULL" if applied else "s.applied_at IS NULL")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = self.connection.execute(
            f"""SELECT j.id, j.company, j.job_id, j.first_seen_at, j.last_seen_at,
                      s.applied_at, COALESCE(s.content_updated_at, j.first_seen_at) AS updated_at,
                      d.title, d.locations, d.posted_at, d.posted_on,
                      d.employer_updated_at, d.employer_updated_on, d.work_site, d.employment_type, d.job_url
               FROM jobs j JOIN job_details d ON d.job_record_id = j.id
               LEFT JOIN job_state s ON s.job_record_id = j.id
               {where} ORDER BY {orders[sort]}, j.id DESC""", parameters,
        ).fetchall()
        result = [dict(row) for row in rows]
        for row in result:
            row["locations"] = json.loads(row["locations"])
        if sort.startswith(("posted_", "employer_")) or sort == "new_first":
            kind = "posted" if sort.startswith("posted_") or sort == "new_first" else (
                "employer_updated" if sort.startswith("employer_updated_") else None)
            direction = 1 if sort.endswith("_asc") else -1
            def order(row):
                key = activity_key(row, kind)
                return (key is None, direction * key if key is not None else 0)
            result.sort(key=order)
        return result

    def set_applied(self, company: str, job_id: str, applied: bool) -> bool:
        """Keep personal application state separate from refreshable provider data."""
        with self.connection:
            cursor = self.connection.execute(
                """INSERT INTO job_state (job_record_id, applied_at)
                   SELECT id, ? FROM jobs WHERE company = ? AND job_id = ?
                   ON CONFLICT(job_record_id) DO UPDATE SET applied_at =
                       CASE WHEN excluded.applied_at IS NULL THEN NULL
                            ELSE COALESCE(job_state.applied_at, excluded.applied_at) END""",
                (utc_now() if applied else None, company, job_id),
            )
        return cursor.rowcount > 0

    def state(self, company: str, job_id: str) -> dict | None:
        row = self.connection.execute(
            """SELECT s.applied_at, COALESCE(s.content_updated_at, j.first_seen_at) AS updated_at,
                      j.first_seen_at, j.last_seen_at
               FROM jobs j LEFT JOIN job_state s ON s.job_record_id = j.id
               WHERE j.company = ? AND j.job_id = ?""", (company, job_id),
        ).fetchone()
        return dict(row) if row else None

    def get(self, company: str, job_id: str) -> SavedJob | None:
        columns = ", ".join(f"d.{column}" for column in _DETAIL_COLUMNS)
        row = self.connection.execute(
            f"""SELECT j.id, j.company, j.job_id, {columns}
                FROM jobs j JOIN job_details d ON d.job_record_id = j.id
                WHERE j.company = ? AND j.job_id = ?""",
            (company, job_id),
        ).fetchone()
        if row is None:
            return None
        values = dict(row)
        local_id = values.pop("id")
        for column in _JSON_COLUMNS:
            if values[column] is not None:
                values[column] = json.loads(values[column])
            if self.observation:
                check_id, revision, cutoff = self.observation
                self.connection.execute("""INSERT INTO crawl_observations
                    (check_id, job_record_id, revision, cutoff, snapshot) VALUES (?, ?, ?, ?, ?)""",
                    (check_id, local_id, revision, cutoff, json.dumps(job.to_dict())))
        return SavedJob(id=local_id, job=Job(**values))

    def close(self) -> None:
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
