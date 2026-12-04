import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from jobcrawler.cli import main
from jobcrawler.crawlers.base import CrawlerError, JobCrawler
from jobcrawler.models import Job, SearchRequest
from jobcrawler.repository import JobRepository
from jobcrawler.service import crawl


class FakeCrawler(JobCrawler):
    company = "microsoft"

    def __init__(self, *, ids=("1", "2", "3"), failures=(), search_failure=False, **kwargs):
        self.ids = ids
        self.failures = failures
        self.search_failure = search_failure

    def search(self, request):
        yield from self.ids
        if self.search_failure:
            raise CrawlerError("search failed")

    def fetch_job(self, job_id, *, location=""):
        if job_id in self.failures:
            raise CrawlerError("details failed")
        return Job(company=self.company, job_id=job_id, title="Engineer", description="Build services.",
                   job_url=f"https://example.com/{job_id}")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.repository = JobRepository(":memory:")
        self.addCleanup(self.repository.close)

    def test_detail_failure_does_not_discard_valid_jobs(self):
        result = crawl(FakeCrawler(failures=("2",)), self.repository, SearchRequest())
        self.assertEqual(result.status, "partial")
        self.assertEqual([saved.job.job_id for saved in result.jobs], ["1", "3"])
        self.assertEqual(result.errors[0].job_id, "2")
        self.assertEqual(result.errors[0].stage, "details")
        self.assertIsNone(self.repository.get("microsoft", "2"))

    def test_search_failure_reports_partial_and_keeps_committed_jobs(self):
        result = crawl(FakeCrawler(ids=("1",), search_failure=True), self.repository, SearchRequest())
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.errors[0].stage, "search")
        self.assertIsNotNone(self.repository.get("microsoft", "1"))

    def test_total_failure_and_empty_success_are_distinct(self):
        failed = crawl(FakeCrawler(ids=(), search_failure=True), self.repository, SearchRequest())
        empty = crawl(FakeCrawler(ids=()), self.repository, SearchRequest())
        self.assertEqual(failed.status, "failed")
        self.assertEqual(empty.status, "complete")
        self.assertEqual(empty.jobs, [])

    def test_duplicates_and_limits_are_respected(self):
        result = crawl(FakeCrawler(ids=("1", "1", "2", "3")), self.repository, SearchRequest(max_jobs=2))
        self.assertEqual([saved.job.job_id for saved in result.jobs], ["1", "2"])

    def test_mismatched_job_is_not_saved(self):
        crawler = FakeCrawler(ids=("1",))
        with patch.object(crawler, "fetch_job", return_value=FakeCrawler().fetch_job("2")):
            result = crawl(crawler, self.repository, SearchRequest())
        self.assertEqual(result.status, "failed")
        self.assertIsNone(self.repository.get("microsoft", "2"))

    def test_cli_emits_parseable_common_response(self):
        output = io.StringIO()
        with patch.dict("jobcrawler.cli.CRAWLERS", {"microsoft": FakeCrawler}), redirect_stdout(output):
            code = main(["--db", ":memory:", "--max-jobs", "1"])
        payload = json.loads(output.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(payload["schema_version"], "1.1")
        self.assertEqual(payload["status"], "complete")
        self.assertEqual(len(payload["jobs"]), 1)
        self.assertIsInstance(payload["jobs"][0]["id"], int)
        self.assertEqual(payload["jobs"][0]["job_id"], "1")

    def test_cli_returns_nonzero_for_failed_crawl(self):
        def failed_crawler(**kwargs):
            return FakeCrawler(ids=(), search_failure=True)
        output = io.StringIO()
        with patch.dict("jobcrawler.cli.CRAWLERS", {"microsoft": failed_crawler}), redirect_stdout(output):
            code = main(["--db", ":memory:"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue())["status"], "failed")

    def test_cli_rejects_invalid_limits_without_crawling(self):
        for arguments in (["--max-jobs", "0"], ["--request-delay", "-1"], ["--request-delay", "nan"]):
            with self.subTest(arguments=arguments), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exc:
                    main(arguments)
                self.assertEqual(exc.exception.code, 2)


if __name__ == "__main__":
    unittest.main()

