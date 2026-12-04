"""Offline regressions for parallel dispatch and upstream admission."""

import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import Mock, patch

import requests

from jobcrawler.alerts import AlertManager
from jobcrawler.checks import CheckRunner
from jobcrawler.crawlers.base import CrawlBudgetReached, JobCrawler, RateLimitError
from jobcrawler.crawlers.common import HttpCrawler
from jobcrawler.models import Job, SearchRequest
from jobcrawler.pacing import PacedAdapter, UpstreamPacer
from jobcrawler.repository import JobRepository



NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


class ParallelChecksTests(unittest.TestCase):
    def wait_for(self, runner, check_id):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            check = runner.get(check_id)
            if check["status"] != "running":
                return check
            sleep(0.01)
        self.fail("Background check did not complete")

    def test_bounded_parallel_crawls_and_stable_results(self):
        gate = threading.Barrier(2)

        class First(JobCrawler):
            company = "first"

            def search(self, request):
                gate.wait(timeout=3)
                yield "one"

            def fetch_job(self, job_id, *, location=""):
                return Job(self.company, job_id, "Engineer", "Build things",
                           "https://example.test/job")

        class Second(First):
            company = "second"

        class Third(First):
            company = "third"

            def search(self, request):
                yield "one"

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "jobs.sqlite3"
            runner = CheckRunner(path, {"first": First, "second": Second, "third": Third},
                                 workers=2, clock=lambda: NOW)
            try:
                check = runner.start("all", SearchRequest(), revision=3)
                result = self.wait_for(runner, check["id"])
                self.assertEqual(result["status"], "complete")
                self.assertEqual(result["saved"], 3)
                self.assertEqual(result["active_companies"], [])
                self.assertEqual([item["company"] for item in result["company_results"]],
                                 ["first", "second", "third"])
                with runner._connection() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM crawl_observations").fetchone()[0], 3)
                self.assertEqual(runner.scheduled_due(["first", "second", "third"], NOW), [])
            finally:
                runner.close()

    def test_limited_upstream_defers_its_peer_and_other_company_completes(self):
        class Limited(HttpCrawler):
            company = "limited"
            URL = "https://limited.test/search"
            DEFAULT_PARAMETERS = {"max_pages": 1, "timeout": 1, "request_delay": 0}

            def search(self, request):
                return iter(self._json("GET", self.URL)["ids"])

            def fetch_job(self, job_id, *, location=""):
                return Job(self.company, job_id, "Engineer", "Build things", "https://example.test/job")

        class Peer(Limited):
            company = "peer"

        class Other(Limited):
            company = "other"
            URL = "https://other.test/search"

        def send(request, **kwargs):
            response = requests.Response()
            response.request = request
            response.url = request.url
            response.status_code = 429 if "limited.test" in request.url else 200
            response.headers["Retry-After"] = "120"
            response._content = b'{"ids":["one"]}'
            response._content_consumed = True
            return response

        providers = {"limited": Limited, "peer": Peer, "other": Other}
        with tempfile.TemporaryDirectory() as folder:
            runner = CheckRunner(Path(folder) / "jobs.sqlite3", providers, workers=2, clock=lambda: NOW)
            try:
                with patch("requests.adapters.HTTPAdapter.send", side_effect=send) as transport:
                    check = runner.start("all", SearchRequest())
                    result = self.wait_for(runner, check["id"])
                self.assertEqual(result["status"], "partial")
                self.assertEqual([row["status"] for row in result["company_results"]],
                                 ["failed", "deferred", "complete"])
                self.assertEqual(transport.call_count, 2)
                self.assertEqual(result["saved"], 1)
                self.assertEqual(result["http_attempts"], 2)
            finally:
                runner.close()

    def test_cadence_and_cooldown_survive_runner_restart(self):
        class Example(JobCrawler):
            company = "example"
            HOST = "example.test"

            def search(self, request):
                return iter(())

            def fetch_job(self, job_id, *, location=""):
                raise AssertionError("No jobs")

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "jobs.sqlite3"
            providers = {"example": Example}
            runner = CheckRunner(path, providers, clock=lambda: NOW)
            try:
                self.wait_for(runner, runner.start("example", SearchRequest())["id"])
                runner.pacer.cooldown("example.test", "1200")
            finally:
                runner.close()
            restarted = CheckRunner(path, providers, clock=lambda: NOW + timedelta(minutes=16))
            try:
                check = restarted.start("all", SearchRequest(), trigger="alerts", revision=8)
                result = self.wait_for(restarted, check["id"])
                self.assertEqual(result["status"], "deferred")
                self.assertEqual(restarted.scheduled_due(["example"], NOW + timedelta(minutes=19)), [])
                self.assertEqual(restarted.scheduled_due(["example"], NOW + timedelta(minutes=20)), ["example"])
            finally:
                restarted.close()


    def test_interrupted_crawl_replays_the_original_observation(self):
        class Example(JobCrawler):
            company = "example"

            def search(self, request):
                return iter(())

            def fetch_job(self, job_id, *, location=""):
                raise AssertionError("No jobs")

        providers = {"example": Example}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "jobs.sqlite3"
            runner = CheckRunner(path, providers, clock=lambda: NOW)
            manager = AlertManager(path, runner, telegram=Mock(), tokens=Mock(), clock=lambda: NOW)
            try:
                manager.save({"enabled": True, "chat_id": "123"})
                revision = manager.status()["revision"]
                cutoff = "2026-12-04"
                check_id = runner._create("example", SearchRequest(since_date=cutoff))
                job = Job("example", "one", "Engineer", "Build things", "https://example.test/job",
                          posted_on="2026-12-04", employer_updated_on="2026-12-04")
                with JobRepository(path, observation=(check_id, revision, cutoff)) as repository:
                    repository.save(job)
                with JobRepository(path) as repository:
                    repository.save(replace(job, employer_updated_on="2026-12-05"))
            finally:
                manager.close()
                runner.close()

            restarted = CheckRunner(path, providers, clock=lambda: NOW)
            manager = AlertManager(path, restarted, telegram=Mock(), tokens=Mock(), clock=lambda: NOW)
            try:
                self.assertEqual(restarted.get(check_id)["status"], "interrupted")
                manager._capture_ready(manager.status(), NOW)
                manager._capture_ready(manager.status(), NOW)
                with manager.connection() as connection:
                    observation = connection.execute("SELECT employer_updated_on FROM alert_seen").fetchone()
                    self.assertEqual(observation["employer_updated_on"], "2026-12-04")
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM alert_events").fetchone()[0], 1)
            finally:
                manager.close()
                restarted.close()

class PacingTests(unittest.TestCase):
    def test_rate_limit_blocks_shared_group_and_attempt_budget_is_exact(self):
        cooldown = {}
        pacer = UpstreamPacer(cooldown.get, cooldown.__setitem__,
                              groups={"one.test": "shared", "two.test": "shared"}, clock=lambda: NOW)
        adapter = PacedAdapter(pacer, threading.Event(), 0, attempts=2, seconds=10)
        limited = requests.Response()
        limited.status_code = 429
        limited.headers["Retry-After"] = "120"
        limited._content = b""
        limited._content_consumed = True
        ok = requests.Response()
        ok.status_code = 200
        ok._content = b""
        ok._content_consumed = True

        def request(host):
            return requests.Request("GET", "https://" + host).prepare()

        with patch("requests.adapters.HTTPAdapter.send", side_effect=[limited, ok]) as send:
            with self.assertRaises(RateLimitError):
                adapter.send(request("one.test"), timeout=5)
            with self.assertRaises(RateLimitError):
                adapter.send(request("two.test"), timeout=5)
            self.assertEqual(adapter.send(request("other.test"), timeout=5).status_code, 200)
            with self.assertRaises(CrawlBudgetReached):
                adapter.send(request("other.test"), timeout=5)
        self.assertEqual(send.call_count, 2)
