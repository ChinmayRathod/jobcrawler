import io
import socket
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from contextlib import redirect_stderr
from unittest.mock import patch

from jobcrawler.crawlers.base import CrawlerError, JobCrawler, RateLimitError, RetryableCrawlerError
from jobcrawler.models import Job, utc_now
from jobcrawler.repository import JobRepository
from jobcrawler.web import create_app, main


class ExampleCrawler(JobCrawler):
    company = "microsoft"

    def __init__(self, **kwargs):
        pass

    def search(self, request):
        yield from ["101", "102"][:request.max_jobs]

    def fetch_job(self, job_id, *, location=""):
        return Job(company=self.company, job_id=job_id, title="Example engineer",
                   description="Build things. <script>untrusted()</script>",
                   locations=[location], job_url=f"https://example.com/{job_id}")


class WebTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "jobs.sqlite3"
        self.providers = {"microsoft": ExampleCrawler}
        self.app = create_app(self.database, providers=self.providers)
        self.runner = self.app.extensions["check_runner"]
        self.addCleanup(self.runner.close)
        self.client = self.app.test_client()
        self.headers = {"X-Local-Token": self.app.config["LOCAL_TOKEN"]}

    def start(self, **overrides):
        return self.client.post("/api/checks", json={"company": "microsoft", "query": "Engineer", "location": "India", "max_jobs": 2, **overrides}, headers=self.headers)

    def finish(self, check_id):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            check = self.client.get(f"/api/checks/{check_id}").get_json()
            if check["status"] != "running":
                return check
            time.sleep(0.01)
        self.fail("Background check did not finish")

    def test_page_and_assets_are_served_locally(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Check for new jobs", response.data)
        for path in ("/static/app.css", "/static/app.js"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            response.close()
        companies = self.client.get("/api/companies").get_json()["companies"]
        self.assertEqual([(c["id"], c["name"]) for c in companies], [("microsoft", "Microsoft")])
        self.assertEqual(companies[0]["defaults"], {
            "query": "Software Engineer II", "location": "india", "max_jobs": 25, "include_remote": True, "since_date": None,
        })
        self.assertFalse(companies[0]["supports_remote_filter"])

    def test_diagnostics_reports_progress_and_safe_logs(self):
        entered = threading.Event()
        release = threading.Event()

        class BlockingCrawler(ExampleCrawler):
            def search(self, request):
                entered.set()
                if not release.wait(5):
                    raise AssertionError("Test did not release the crawler")
                return super().search(request)

        self.providers["microsoft"] = BlockingCrawler
        page = self.client.get("/diagnostics")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Recent company crawls", page.data)
        self.assertIn(b"diagnostics.js", page.data)
        self.assertEqual(self.client.get("/api/diagnostics").get_json()["recent"], [])
        self.assertEqual(self.client.post("/api/diagnostics", headers=self.headers).status_code, 405)

        with self.assertLogs("jobcrawler.checks") as logs:
            try:
                check_id = self.start(query="private-search-sentinel").get_json()["id"]
                self.assertTrue(entered.wait(5))
                active = self.client.get("/api/diagnostics").get_json()
                self.assertEqual(active["worker_capacity"], 4)
                self.assertEqual(active["running"], [{"company": "microsoft", "name": "Microsoft"}])
            finally:
                release.set()
            self.finish(check_id)
        response = self.client.get("/api/diagnostics")
        result = response.get_json()
        self.assertEqual(result["running"], [])
        self.assertEqual(result["recent"][0]["id"], check_id)
        self.assertEqual(result["recent"][0]["status"], "complete")
        self.assertEqual(result["recent"][0]["http_attempts"], 0)
        output = "\n".join(logs.output)
        self.assertIn("crawl.started", output)
        self.assertIn("crawl.finished", output)
        self.assertIn(check_id, output)
        self.assertNotIn("private-search-sentinel", output + response.get_data(as_text=True))
        self.assertNotIn("https://example.com", output + response.get_data(as_text=True))

    def test_diagnostics_reports_cooldowns_without_exception_values(self):
        class ProblemCrawler(ExampleCrawler):
            def search(self, request):
                raise RuntimeError("https://example.test/secret-token")

        self.providers["microsoft"] = ProblemCrawler
        with self.assertLogs("jobcrawler.checks") as logs:
            check_id = self.start().get_json()["id"]
            self.assertEqual(self.finish(check_id)["status"], "failed")
        self.assertIn("error_type=RuntimeError", "\n".join(logs.output))
        self.assertNotIn("secret-token", "\n".join(logs.output))

        class CoolingCrawler(ExampleCrawler):
            def search(self, request):
                raise RateLimitError("Try again later", 60)

        self.providers["microsoft"] = CoolingCrawler
        self.finish(self.start().get_json()["id"])
        result = self.client.get("/api/diagnostics").get_json()
        self.assertIsNotNone(result["schedule"][0]["retry_at"])
        self.assertEqual(result["recent"][0]["status"], "failed")

    def test_manual_check_queues_alerts_using_telegram_eligibility(self):
        class ManualCrawler(ExampleCrawler):
            def fetch_job(self, job_id, *, location=""):
                job = super().fetch_job(job_id, location=location)
                return replace(job, posted_on="2020-01-01") if job_id == "102" else job

        self.providers["microsoft"] = ManualCrawler
        manager = self.app.extensions["alert_manager"]
        with patch.object(manager.tokens, "get", return_value="configured"), \
             patch.object(manager.telegram, "send", return_value=1) as send, \
             patch.object(self.runner, "scheduled_due", return_value=[]):
            manager.save({"enabled": True, "chat_id": "123"})
            check = self.finish(self.start().get_json()["id"])
            self.assertEqual(check["matched"], 2)
            manager.tick()
            manager.tick()

        send.assert_called_once()
        message = send.call_args.args[2]
        self.assertIn("https://example.com/101", message)
        self.assertNotIn("https://example.com/102", message)

    def test_company_defaults_reach_background_crawler_and_explicit_inputs_win(self):
        received = []

        class Configured(ExampleCrawler):
            DEFAULT_PARAMETERS = {"query": "Python", "location": "Canada", "max_jobs": 1,
                                  "include_remote": False, "since_date": None}
            supports_remote_filter = True

            def search(self, request):
                received.append(request)
                yield from super().search(request)

        self.providers["microsoft"] = Configured
        company = self.client.get("/api/companies").get_json()["companies"][0]
        self.assertEqual(company["defaults"], Configured.DEFAULT_PARAMETERS)
        self.assertTrue(company["supports_remote_filter"])
        response = self.client.post("/api/checks", json={"company": "microsoft"}, headers=self.headers)
        self.assertEqual(response.status_code, 202)
        result = self.finish(response.get_json()["id"])
        self.assertEqual(result["status"], "complete")
        self.assertEqual(received[0].__dict__, Configured.DEFAULT_PARAMETERS)
        self.finish(self.start(query="Java", include_remote=True).get_json()["id"])
        self.assertEqual(received[1].query, "Java")
        self.assertTrue(received[1].include_remote)

    def test_first_check_is_new_and_second_check_keeps_same_ids(self):
        response = self.start()
        self.assertEqual(response.status_code, 202)
        first = self.finish(response.get_json()["id"])
        self.assertEqual(first["status"], "complete")
        self.assertEqual(first["new_job_ids"], ["101", "102"])
        first_jobs = self.client.get("/api/workspace?company=microsoft").get_json()["jobs"]
        second = self.finish(self.start().get_json()["id"])
        self.assertEqual(second["status"], "complete")
        self.assertEqual(second["new_job_ids"], [])
        workspace = self.client.get("/api/workspace?company=microsoft").get_json()
        self.assertEqual([job["id"] for job in workspace["jobs"]], [job["id"] for job in first_jobs])
        self.assertEqual(len(workspace["checks"]), 2)
        detail = self.client.get("/api/jobs/microsoft/101").get_json()
        self.assertIn("<script>", detail["description"])
        self.assertEqual(self.client.get("/api/jobs/microsoft/missing").status_code, 404)

    def test_existing_cli_data_is_preserved_and_not_reported_as_new(self):
        with JobRepository(self.database) as repository:
            saved = repository.save(ExampleCrawler().fetch_job("101"))
        result = self.finish(self.start().get_json()["id"])
        self.assertEqual(result["new_job_ids"], ["102"])
        with JobRepository(self.database) as repository:
            self.assertEqual(repository.get("microsoft", "101").id, saved.id)

    def test_rate_limit_is_visible_and_prevents_immediate_recheck(self):
        class Limited(ExampleCrawler):
            def search(self, request):
                raise RateLimitError("Microsoft is rate limiting requests (HTTP 429).", 90)

        self.providers["microsoft"] = Limited
        result = self.finish(self.start().get_json()["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("HTTP 429", result["errors"][0]["message"])
        self.assertIsNotNone(result["retry_at"])
        self.assertEqual(self.start().status_code, 429)

    def test_rate_limit_during_details_stops_further_requests_and_preserves_new_jobs(self):
        fetched = []

        class Limited(ExampleCrawler):
            def search(self, request):
                yield from ["101", "102", "103"]

            def fetch_job(self, job_id, **kwargs):
                fetched.append(job_id)
                if job_id == "102":
                    raise RateLimitError("HTTP 429", 60)
                return super().fetch_job(job_id, **kwargs)

        self.providers["microsoft"] = Limited
        result = self.finish(self.start(max_jobs=3).get_json()["id"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["new_job_ids"], ["101"])
        self.assertEqual(fetched, ["101", "102"])

    def test_partial_failure_keeps_successful_jobs(self):
        class Partial(ExampleCrawler):
            def fetch_job(self, job_id, **kwargs):
                if job_id == "102":
                    raise CrawlerError("Position unavailable")
                return super().fetch_job(job_id, **kwargs)

        self.providers["microsoft"] = Partial
        result = self.finish(self.start().get_json()["id"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["new_job_ids"], ["101"])
        self.assertEqual(result["saved"], 1)

    def test_source_warnings_survive_all_company_history_and_restart(self):
        class Advisory(ExampleCrawler):
            warnings = ("The source count exceeds its available listings.",)

        self.providers["microsoft"] = Advisory
        result = self.finish(self.start(company="all").get_json()["id"])
        expected = [{"company": "microsoft", "message": Advisory.warnings[0]}]
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["warnings"], expected)
        self.assertEqual(result["company_results"][0]["warnings"], expected)
        self.assertEqual(result["saved"], 2)
        self.runner.close()
        reopened = create_app(self.database, providers=self.providers)
        self.addCleanup(reopened.extensions["check_runner"].close)
        workspace = reopened.test_client().get("/api/workspace?company=all").get_json()
        self.assertEqual(workspace["checks"][0]["warnings"], expected)
        child = reopened.extensions["check_runner"].history("microsoft")[0]
        self.assertEqual(child["warnings"], expected)
        # Older check summaries get an empty warnings field without a data migration.
        with self.runner._connection() as connection:
            import json
            summary = json.loads(connection.execute("SELECT summary FROM checks WHERE id = ?", (result["id"],)).fetchone()[0])
            summary.pop("warnings")
            connection.execute("UPDATE checks SET summary = ? WHERE id = ?", (json.dumps(summary), result["id"]))
        self.assertEqual(self.runner.get(result["id"])["warnings"], [])

    def test_service_unavailable_cooldown_applies_to_manual_and_all_company_checks(self):
        class Unavailable(ExampleCrawler):
            def search(self, request):
                raise RetryableCrawlerError("Provider temporarily unavailable (HTTP 503).", 90)

        self.providers["microsoft"] = Unavailable
        first = self.finish(self.start().get_json()["id"])
        self.assertEqual(first["status"], "failed")
        self.assertIsNotNone(first["retry_at"])
        response = self.start()
        self.assertEqual(response.status_code, 429)
        self.assertIn("cooling down", response.get_json()["error"])
        combined = self.finish(self.start(company="all").get_json()["id"])
        self.assertEqual(combined["status"], "deferred")
        self.assertIn("cooling down", combined["warnings"][0]["message"])
        self.assertEqual(combined["checked"], 0)

    def test_busy_check_rejects_duplicate_start_and_exposes_progress(self):
        release = threading.Event()
        self.addCleanup(release.set)

        class Slow(ExampleCrawler):
            def search(self, request):
                release.wait(timeout=3)
                yield "101"

        self.providers["microsoft"] = Slow
        started = self.start().get_json()
        try:
            duplicate = self.start()
            self.assertEqual(duplicate.status_code, 409)
            self.assertEqual(duplicate.get_json()["active_id"], started["id"])
            self.assertEqual(self.client.get("/api/workspace").get_json()["active_check"]["id"], started["id"])
        finally:
            release.set()
        self.finish(started["id"])

    def test_history_survives_restart(self):
        result = self.finish(self.start().get_json()["id"])
        self.runner.close()
        reopened = create_app(self.database, providers=self.providers)
        self.addCleanup(reopened.extensions["check_runner"].close)
        workspace = reopened.test_client().get("/api/workspace").get_json()
        self.assertEqual(workspace["checks"][0]["id"], result["id"])
        self.assertEqual(len(workspace["jobs"]), 2)

    def test_interrupted_run_is_recovered_without_losing_saved_data(self):
        result = self.finish(self.start().get_json()["id"])
        with self.runner._connection() as connection:
            connection.execute("UPDATE checks SET status = 'running' WHERE id = ?", (result["id"],))
        reopened = create_app(self.database, providers=self.providers)
        self.addCleanup(reopened.extensions["check_runner"].close)
        workspace = reopened.test_client().get("/api/workspace").get_json()
        self.assertEqual(workspace["checks"][0]["status"], "interrupted")
        self.assertEqual(len(workspace["jobs"]), 2)

    def test_input_validation_and_local_action_token(self):
        self.assertEqual(self.client.post("/api/checks", json={"company": "microsoft"}).status_code, 403)
        for overrides in ({"company": "unknown"}, {"max_jobs": 0}, {"max_jobs": 201}, {"max_jobs": True},
                          {"include_remote": "yes"}, {"query": []}, {"location": "x" * 201}):
            with self.subTest(overrides=overrides):
                self.assertEqual(self.start(**overrides).status_code, 400)
        self.assertEqual(self.client.get("/api/workspace?company=unknown").status_code, 400)
        self.assertEqual(self.client.get("/api/checks/missing").status_code, 404)
        self.assertEqual(self.client.get("/", base_url="http://untrusted.example").status_code, 400)

    def test_all_company_check_preserves_colliding_ids_and_reports_each_company(self):
        class Other(ExampleCrawler):
            company = "other"

        self.providers["other"] = Other
        response = self.start(company="all")
        self.assertEqual(response.status_code, 202)
        result = self.finish(response.get_json()["id"])
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["companies_done"], 2)
        self.assertEqual(result["saved"], 4)
        self.assertEqual({(job["company"], job["job_id"]) for job in result["new_jobs"]},
                         {("microsoft", "101"), ("microsoft", "102"), ("other", "101"), ("other", "102")})
        workspace = self.client.get("/api/workspace?company=all").get_json()
        self.assertEqual(len(workspace["jobs"]), 4)
        self.assertEqual(workspace["counts"]["new"], 4)
        self.assertEqual(len(workspace["checks"]), 1)  # Child checks do not duplicate the batch in All history.
        single = self.client.get("/api/workspace?company=other").get_json()
        self.assertEqual(len(single["jobs"]), 2)
        self.assertEqual(single["checks"][0]["parent_id"], result["id"])
        repeated = self.finish(self.start(company="all").get_json()["id"])
        self.assertEqual(repeated["new_jobs"], [])
        self.assertEqual(repeated["saved"], 4)

    def test_all_company_check_continues_after_one_provider_fails(self):
        class Failed(ExampleCrawler):
            def search(self, request):
                raise CrawlerError("Provider unavailable")

        class Other(ExampleCrawler):
            company = "other"

        self.providers.update(microsoft=Failed, other=Other)
        result = self.finish(self.start(company="all").get_json()["id"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["saved"], 2)
        self.assertEqual(result["companies_done"], 2)
        self.assertEqual(result["errors"][0]["company"], "microsoft")
        self.assertEqual([row["status"] for row in result["company_results"]], ["failed", "complete"])

    def test_all_company_check_skips_existing_cooldown_but_checks_other_providers(self):
        called = []

        class Limited(ExampleCrawler):
            def search(self, request):
                called.append("limited")
                raise RateLimitError("HTTP 429", 90)

        class Other(ExampleCrawler):
            company = "other"

        self.providers.update(microsoft=Limited, other=Other)
        self.finish(self.start().get_json()["id"])
        result = self.finish(self.start(company="all").get_json()["id"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(called, ["limited"])
        self.assertEqual(result["saved"], 2)

    def test_applied_jobs_move_between_views_and_stay_applied_after_check(self):
        self.finish(self.start().get_json()["id"])
        url = "/api/jobs/microsoft/101/applied"
        self.assertEqual(self.client.post(url, json={"applied": True}).status_code, 403)
        self.assertEqual(self.client.post(url, json={"applied": "yes"}, headers=self.headers).status_code, 400)
        applied = self.client.post(url, json={"applied": True}, headers=self.headers)
        self.assertEqual(applied.status_code, 200)
        self.assertIsNotNone(applied.get_json()["applied_at"])
        workspace = self.client.get("/api/workspace?company=all").get_json()
        self.assertEqual([job["job_id"] for job in workspace["jobs"]], ["102"])
        self.assertEqual(workspace["counts"], {"available": 1, "applied": 1, "new": 1, "undated": 0, "older": 0, "future": 0})
        self.finish(self.start().get_json()["id"])
        applied_jobs = self.client.get("/api/workspace?company=all&view=applied&sort=applied_desc").get_json()["jobs"]
        self.assertEqual([job["job_id"] for job in applied_jobs], ["101"])
        self.assertEqual(self.client.get("/api/jobs/microsoft/101").get_json()["applied_at"], applied.get_json()["applied_at"])
        self.assertEqual(self.client.get("/applied").status_code, 200)
        self.client.post(url, json={"applied": False}, headers=self.headers)
        self.assertEqual(len(self.client.get("/api/workspace?company=all").get_json()["jobs"]), 2)
        self.assertEqual(self.client.get("/api/workspace?company=all&view=applied").get_json()["jobs"], [])
        self.assertEqual(self.client.post("/api/jobs/microsoft/absent/applied", json={"applied": True}, headers=self.headers).status_code, 404)

    def test_new_first_sort_and_new_filter_identity_are_company_scoped(self):
        class Other(ExampleCrawler):
            company = "other"

        self.providers["other"] = Other
        with JobRepository(self.database) as repository:
            repository.save(ExampleCrawler().fetch_job("101"))
        self.finish(self.start(company="all").get_json()["id"])
        jobs = self.client.get("/api/workspace?company=all&sort=new_first").get_json()["jobs"]
        self.assertEqual([job["is_new"] for job in jobs], [True, True, True, False])
        self.assertEqual((jobs[-1]["company"], jobs[-1]["job_id"]), ("microsoft", "101"))
        other = [job for job in jobs if job["company"] == "other" and job["job_id"] == "101"][0]
        self.assertTrue(other["is_new"])
        self.assertEqual(self.client.get("/api/workspace?sort=invalid").status_code, 400)
        self.assertEqual(self.client.get("/api/workspace?view=invalid").status_code, 400)

    def test_alert_subset_uses_existing_cooldowns_and_per_company_caps(self):
        from jobcrawler.models import SearchRequest
        attempts = []

        class Limited(ExampleCrawler):
            def search(self, request):
                attempts.append(self.company)
                raise RateLimitError("Rate limited", 120)

        class Amazon(ExampleCrawler):
            company = "amazon"

        class Unselected(ExampleCrawler):
            company = "oracle"
            def search(self, request):
                self.fail("Unselected company was searched")

        self.providers.update(microsoft=Limited, amazon=Amazon, oracle=Unselected)
        self.finish(self.start().get_json()["id"])
        started = self.runner.start("all", SearchRequest(max_jobs=1),
                                    companies=["microsoft", "amazon"], trigger="alerts")
        result = self.finish(started["id"])
        self.assertEqual(result["companies"], ["microsoft", "amazon"])
        self.assertEqual(result["trigger"], "alerts")
        self.assertEqual(result["companies_total"], 2)
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["saved_jobs"], [{"company": "amazon", "job_id": "101"}])
        self.assertEqual(attempts, ["microsoft"])
        self.assertEqual(result["company_results"][0]["status"], "deferred")

    def test_batch_busy_state_is_parent_not_individual_child(self):
        release = threading.Event()
        self.addCleanup(release.set)

        class Slow(ExampleCrawler):
            def search(self, request):
                release.wait(timeout=3)
                yield "101"

        self.providers["microsoft"] = Slow
        started = self.start(company="all").get_json()
        try:
            self.assertEqual(self.runner.active()["id"], started["id"])
            self.assertEqual(self.runner.active()["company"], "all")
            self.assertEqual(self.start().status_code, 409)
        finally:
            release.set()
        self.finish(started["id"])

    def test_old_check_schema_is_migrated_and_recent_history_is_preserved(self):
        import sqlite3
        old_path = Path(self.directory.name) / "old.sqlite3"
        with sqlite3.connect(old_path) as connection:
            connection.execute("""CREATE TABLE checks (id TEXT PRIMARY KEY, company TEXT NOT NULL,
                parameters TEXT NOT NULL, status TEXT NOT NULL, started_at TEXT NOT NULL,
                finished_at TEXT, summary TEXT NOT NULL)""")
            connection.execute("""INSERT INTO checks VALUES ('old', 'microsoft', '{}', 'complete',
                ?, ?, '{"new_job_ids": ["101"], "saved_job_ids": ["101"]}')""", (utc_now(), utc_now()))
            connection.execute("""INSERT INTO checks VALUES ('expired', 'microsoft', '{}', 'complete',
                '2024-01-01', '2024-01-01', '{}')""")
        connection.close()
        migrated = create_app(old_path, providers=self.providers)
        self.addCleanup(migrated.extensions["check_runner"].close)
        old = migrated.extensions["check_runner"].get("old")
        self.assertIsNone(old["parent_id"])
        self.assertIsNone(migrated.extensions["check_runner"].get("expired"))
        self.assertEqual(old["new_jobs"], [{"company": "microsoft", "job_id": "101"}])


class WebStartupTests(unittest.TestCase):
    def test_occupied_port_rejected_before_database_or_server_start(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as existing:
            existing.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            existing.bind(("127.0.0.1", 0))
            existing.listen(1)
            port = existing.getsockname()[1]
            error = io.StringIO()
            with patch("jobcrawler.web.create_app") as create, redirect_stderr(error):
                with self.assertRaises(SystemExit) as result:
                    main(["--port", str(port)])
                self.assertEqual(result.exception.code, 2)
                create.assert_not_called()
            self.assertIn(f"Cannot start on port {port}", error.getvalue())
            self.assertIn("Stop the existing application", error.getvalue())


if __name__ == "__main__":
    unittest.main()
