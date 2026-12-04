"""Shared employer-date behavior, persistence, and API integration."""

import io
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from jobcrawler.cli import main
from jobcrawler.crawlers.base import CrawlerError, JobCrawler
from jobcrawler.crawlers.common import source_calendar_date
from jobcrawler.dates import classify, employer_update_advanced, notification_key, yesterday
from jobcrawler.models import Job, SearchRequest
from jobcrawler.providers import CRAWLERS
from jobcrawler.repository import JobRepository
from jobcrawler.service import crawl
from jobcrawler.web import create_app

NOW = datetime(2026, 9, 22, 10, tzinfo=timezone.utc)
CUTOFF = "2026-09-21"


def job(job_id="1", **values):
    return Job(company="microsoft", job_id=job_id, title="Engineer", description="Build things.",
               job_url=f"https://example.com/{job_id}", **values)


class DateCrawler(JobCrawler):
    company = "microsoft"
    jobs = [job("old", posted_on="2026-08-01"), job("recent", posted_on=CUTOFF),
            job("updated", posted_on="2026-08-01", employer_updated_at="2026-09-22T09:00:00Z"),
            job("unknown"), job("future", posted_on="2099-01-01")]

    def __init__(self, **kwargs):
        pass

    def search(self, request):
        yield from [j.job_id for j in self.jobs]

    def fetch_job(self, job_id, *, location=""):
        return replace(next(j for j in self.jobs if j.job_id == job_id), company=self.company)


class DateRulesTests(unittest.TestCase):
    def test_inclusive_dates_and_independent_employer_updates(self):
        cases = [({"posted_on": "2026-09-20"}, "older"),
                 ({"posted_on": CUTOFF}, "matching"),
                 ({"posted_on": "2026-09-22"}, "matching"),
                 ({"posted_on": "2026-08-01", "employer_updated_on": CUTOFF}, "matching"),
                 ({"posted_on": CUTOFF, "employer_updated_on": "2026-08-01"}, "matching"),
                 ({"posted_on": CUTOFF, "employer_updated_at": "2099-01-01T00:00:00Z"}, "matching"),
                 ({"posted_on": "2099-01-01"}, "future"),
                 ({"employer_updated_at": "2026-09-22T11:00:00Z"}, "future"),
                 ({}, "undated")]
        for values, expected in cases:
            with self.subTest(values=values):
                self.assertEqual(classify(job(**values), CUTOFF, now=NOW), expected)
        self.assertEqual(classify(job(fetched_at=NOW.isoformat()), CUTOFF, now=NOW), "undated")
        self.assertEqual(classify({"posted_at": "invalid", "updated_at": NOW.isoformat()}, CUTOFF, now=NOW), "undated")
        self.assertEqual(classify(job(), None, now=NOW), "matching")

    def test_india_midnight_is_inclusive(self):
        self.assertEqual(classify(job(posted_at="2026-09-20T18:30:00Z"), CUTOFF, now=NOW), "matching")
        self.assertEqual(classify(job(posted_at="2026-09-20T18:29:59Z"), CUTOFF, now=NOW), "older")
        self.assertEqual(classify(job(posted_at="2026-09-20T14:30:00-04:00"), CUTOFF, now=NOW), "matching")

    def test_yesterday_is_recomputed_in_india_across_boundaries(self):
        self.assertEqual(yesterday(datetime.fromisoformat("2026-12-31T18:30:00+00:00")), "2026-12-31")
        self.assertEqual(yesterday(datetime.fromisoformat("2026-03-01T00:00:00+00:00")), "2026-02-28")
        self.assertEqual(yesterday(datetime.fromisoformat("2024-03-01T00:00:00+00:00")), "2024-02-29")
        with patch("jobcrawler.dates.now_utc", side_effect=[NOW, NOW.replace(day=23)]):
            self.assertEqual(yesterday(), "2026-09-21")
            self.assertEqual(yesterday(), "2026-09-22")

    def test_invalid_cutoffs_and_calendar_source_formats(self):
        for value in ("2026-02-29", "20260921", "2026-9-21", "yesterday", "", True, 123):
            with self.subTest(value=value), self.assertRaises(ValueError):
                SearchRequest(since_date=value)
        self.assertEqual(source_calendar_date("September 21, 2026", "%B %d, %Y"), CUTOFF)
        self.assertEqual(source_calendar_date("2026-09-21 12:00 AM", "%Y-%m-%d %I:%M %p"), CUTOFF)
        self.assertIsNone(source_calendar_date(None))
        with self.assertRaises(CrawlerError):
            source_calendar_date("2026-02-30")

    def test_notification_keys_exclude_unknown_future_applied_and_are_stable(self):
        current = job(posted_on="2026-08-01", employer_updated_at="2026-09-21T09:00:00Z")
        key = notification_key(current, CUTOFF, now=NOW)
        self.assertEqual(key, ("microsoft", "1", "2026-09-21T09:00:00+00:00"))
        same = replace(current, employer_updated_at="2026-09-21T10:00:00+01:00", fetched_at=NOW.isoformat())
        self.assertEqual(notification_key(same, CUTOFF, now=NOW), key)
        self.assertFalse(employer_update_advanced(current, same))
        newer = replace(current, employer_updated_at="2026-09-22T09:00:00Z")
        self.assertTrue(employer_update_advanced(current, newer))
        self.assertNotEqual(notification_key(newer, CUTOFF, now=NOW), key)
        for candidate in (job(), job(posted_on="2026-08-01"), job(employer_updated_on="2099-01-01")):
            self.assertIsNone(notification_key(candidate, CUTOFF, now=NOW))
        self.assertIsNone(notification_key(current, CUTOFF, applied=True, now=NOW))

    def test_every_registered_provider_accepts_common_cutoff(self):
        for name, provider in CRAWLERS.items():
            with self.subTest(company=name), provider(parameters={"since_date": CUTOFF}) as crawler:
                self.assertIn("since_date", provider.DEFAULT_PARAMETERS)
                self.assertEqual(crawler.search_request().since_date, CUTOFF)
                self.assertEqual(crawler.search_request(since_date="2026-09-22").since_date, "2026-09-22")


class DatePersistenceTests(unittest.TestCase):
    def test_crawl_classifies_but_saves_all_and_does_not_stop_at_old_job(self):
        with JobRepository(":memory:") as repository, patch("jobcrawler.service.now_utc", return_value=NOW):
            result = crawl(DateCrawler(), repository, SearchRequest(since_date=CUTOFF))
            self.assertEqual([s.job.job_id for s in result.jobs], ["recent", "updated"])
            self.assertEqual([s.job.job_id for s in result.undated_jobs], ["unknown"])
            self.assertEqual(len(repository.list_jobs()), 5)
            self.assertEqual(result.counts, {"checked": 5, "saved": 5, "matched": 2, "undated": 1, "older": 1, "future": 1})
            self.assertEqual(result.status, "complete")
            limited = crawl(DateCrawler(), repository, SearchRequest(max_jobs=2, since_date=CUTOFF))
            self.assertEqual(limited.attempted_count, 2)
            self.assertEqual(len(limited.jobs), 1)
            self.assertTrue(limited.scan_limit_reached)

    def test_update_flags_and_applied_state_survive_refreshes(self):
        with JobRepository(":memory:") as repository:
            original = job(posted_on="2026-08-01", employer_updated_on=CUTOFF)
            first = repository.save(original)
            self.assertTrue(first.is_new)
            self.assertFalse(first.is_employer_updated)
            repository.set_applied("microsoft", "1", True)
            self.assertFalse(repository.save(original).is_employer_updated)
            newer = replace(original, employer_updated_on="2026-09-22")
            self.assertTrue(repository.save(newer).is_employer_updated)
            self.assertFalse(repository.save(newer).is_employer_updated)
            self.assertEqual(repository.get("microsoft", "1").id, first.id)
            self.assertIsNotNone(repository.state("microsoft", "1")["applied_at"])

    def test_legacy_database_migration_preserves_saved_jobs_and_marks(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "old.sqlite3"
            with JobRepository(database) as repository:
                identity = repository.save(job(posted_at="2026-09-21T00:00:00Z")).id
                repository.set_applied("microsoft", "1", True)
            connection = sqlite3.connect(database)
            for field in ("employer_updated_at", "posted_on", "employer_updated_on"):
                connection.execute(f"ALTER TABLE job_details DROP COLUMN {field}")
            connection.commit()
            connection.close()
            with JobRepository(database) as repository:
                saved = repository.get("microsoft", "1")
                self.assertEqual(saved.id, identity)
                self.assertIsNone(saved.job.posted_on)
                self.assertIsNotNone(repository.state("microsoft", "1")["applied_at"])
                repository.save(replace(saved.job, employer_updated_on=CUTOFF))
            with JobRepository(database) as repository:
                self.assertEqual(repository.get("microsoft", "1").job.employer_updated_on, CUTOFF)

    def test_sort_by_employer_activity_and_date_only_postings(self):
        with JobRepository(":memory:") as repository, patch("jobcrawler.dates.now_utc", return_value=NOW):
            for candidate in DateCrawler.jobs:
                repository.save(candidate)
            self.assertEqual([j["job_id"] for j in repository.list_jobs(sort="employer_activity_desc")][:3], ["updated", "recent", "old"])
            self.assertEqual([j["job_id"] for j in repository.list_jobs(sort="posted_asc")][:3], ["updated", "old", "recent"])
            self.assertEqual(repository.list_jobs(sort="employer_updated_desc")[0]["job_id"], "updated")

    def test_filtered_cli_response_and_validation(self):
        output = io.StringIO()
        with patch.dict("jobcrawler.cli.CRAWLERS", {"microsoft": DateCrawler}), redirect_stdout(output), patch("jobcrawler.service.now_utc", return_value=NOW):
            self.assertEqual(main(["--db", ":memory:", "--since-date", CUTOFF]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["schema_version"], "1.1")
        self.assertEqual(len(result["jobs"]), 2)
        self.assertEqual(len(result["undated_jobs"]), 1)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            main(["--db", ":memory:", "--since-date", "2026-02-30"])
        self.assertEqual(error.exception.code, 2)


class DateWebTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "web.sqlite3"
        class Other(DateCrawler):
            company = "oracle"
        self.app = create_app(self.database, providers={"microsoft": DateCrawler, "oracle": Other})
        self.addCleanup(self.app.extensions["check_runner"].close)
        self.client = self.app.test_client()
        self.headers = {"X-Local-Token": self.app.config["LOCAL_TOKEN"]}
        for module in ("dates", "service", "web"):
            timer = patch(f"jobcrawler.{module}.now_utc", return_value=NOW)
            timer.start()
            self.addCleanup(timer.stop)

    def run_check(self, company="all"):
        response = self.client.post("/api/checks", json={"company": company, "since_date": CUTOFF}, headers=self.headers)
        self.assertEqual(response.status_code, 202)
        check_id = response.get_json()["id"]
        for _ in range(200):
            check = self.client.get(f"/api/checks/{check_id}").get_json()
            if check["status"] != "running":
                return check
            time.sleep(.01)
        self.fail("Check did not finish")

    def test_all_company_summary_and_workspace_filtering(self):
        check = self.run_check()
        self.assertEqual((check["checked"], check["matched"], check["undated"], check["older"], check["future"]), (10, 4, 2, 2, 2))
        self.assertEqual(len(check["new_jobs"]), 4)
        self.assertEqual(check["since_date"], CUTOFF)
        workspace = self.client.get(f"/api/workspace?company=all&since_date={CUTOFF}").get_json()
        self.assertEqual(len(workspace["jobs"]), 4)
        self.assertEqual(len(workspace["undated_jobs"]), 2)
        self.assertEqual(workspace["counts"]["new"], 4)
        single = self.client.get(f"/api/workspace?company=microsoft&since_date={CUTOFF}").get_json()
        self.assertEqual(len(single["jobs"]), 2)
        self.assertEqual(self.run_check()["new_jobs"], [])
        self.assertEqual(len(self.client.get("/api/workspace?company=all").get_json()["jobs"]), 10)

    def test_applied_page_ignores_cutoff_and_does_not_restore_opportunities(self):
        self.run_check("microsoft")
        for job_id in ("recent", "unknown", "old"):
            self.client.post(f"/api/jobs/microsoft/{job_id}/applied", json={"applied": True}, headers=self.headers)
        self.run_check("microsoft")
        workspace = self.client.get(f"/api/workspace?company=all&since_date={CUTOFF}").get_json()
        self.assertEqual([j["job_id"] for j in workspace["jobs"]], ["updated"])
        self.assertEqual(workspace["undated_jobs"], [])
        applied = self.client.get(f"/api/workspace?company=all&view=applied&since_date={CUTOFF}").get_json()
        self.assertEqual(len(applied["jobs"]), 3)
        self.assertIsNone(applied["since_date"])

    def test_cutoff_validation_and_default_ui_date(self):
        for value in ("2026-02-30", "2026-1-2", "bad"):
            self.assertEqual(self.client.get(f"/api/workspace?company=all&since_date={value}").status_code, 400)
            self.assertEqual(self.client.post("/api/checks", json={"company": "all", "since_date": value}, headers=self.headers).status_code, 400)
        response = self.client.get("/")
        self.assertIn(b'value="2026-09-21"', response.data)
        self.assertIn(b'Employer date unavailable', response.data)
        self.assertIn(b'Posted or updated on or after', response.data)


if __name__ == "__main__":
    unittest.main()
