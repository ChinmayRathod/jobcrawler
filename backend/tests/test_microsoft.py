import unittest
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock

import requests

from jobcrawler.crawlers.base import CrawlerError, RateLimitError
from jobcrawler.crawlers.microsoft import MicrosoftCrawler
from jobcrawler.models import SearchRequest
from jobcrawler.text import html_to_text


def response(data=None, **overrides):
    result = Mock()
    result.json.return_value = {"status": 200, "data": data, **overrides}
    return result


def details(**overrides):
    # Synthetic values, with field names/shape checked against the live API.
    return {
        "id": 101, "displayJobId": "REQ-123", "name": "Software Engineer II",
        "jobDescription": "<b>Overview</b><br><p>Build &amp; test services.</p><ul><li>Python</li></ul>",
        "postedTs": 1704067200, "locations": ["India, Telangana, Hyderabad"],
        "positionUrl": "/careers/job/101", "department": "Software Engineering",
        "workLocationOption": "onsite", "efcustomTextWorkSite": ["3 days / week in-office"],
        "efcustomTextEmploymentType": ["Full-Time"],
        "efcustomTextRoletype": ["Individual Contributor"],
        "efcustomTextCurrentProfession": ["Software Engineering"],
        "efcustomTextTaDisciplineName": ["Software Engineering"],
        "efcustomTextRequiredTravel": ["0-25%"],
        "positionExtraDetails": {"videos": ["irrelevant"]},
        **overrides,
    }


class MicrosoftTests(unittest.TestCase):
    def test_exhausted_http_retries_keep_rate_limit_status(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(429)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with MicrosoftCrawler(request_delay=0) as crawler:
                crawler.BASE_URL = f"http://127.0.0.1:{server.server_port}"
                adapter = crawler.session.get_adapter("https://")
                adapter.max_retries = adapter.max_retries.new(total=1, backoff_factor=0)
                crawler.session.mount("http://", adapter)
                with self.assertRaisesRegex(RateLimitError, "HTTP 429") as raised:
                    list(crawler.search(SearchRequest()))
                self.assertEqual(raised.exception.retry_after, 60)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def crawler(self, responses, **kwargs):
        session = Mock(spec=requests.Session)
        session.get.side_effect = responses
        return MicrosoftCrawler(session=session, request_delay=0, **kwargs), session

    def test_normalizes_selected_fields_and_does_not_fetch_insights_by_default(self):
        crawler, session = self.crawler([response(details())])
        job = crawler.fetch_job("101", location="india")
        self.assertEqual(job.company, "microsoft")
        self.assertEqual(job.job_id, "101")
        self.assertEqual(job.requisition_id, "REQ-123")
        self.assertEqual(job.description, "Overview\nBuild & test services.\nPython")
        self.assertEqual(job.posted_at, "2024-01-01T00:00:00+00:00")
        self.assertEqual(job.job_url, "https://apply.careers.microsoft.com/careers/job/101")
        self.assertEqual(job.work_site, "3 days / week in-office")
        self.assertEqual(job.work_location, "onsite")
        self.assertEqual(job.employment_type, "Full-Time")
        self.assertEqual(job.travel, "0-25%")
        self.assertIsNone(job.insight_skills)
        self.assertNotIn("positionExtraDetails", job.to_dict())
        self.assertEqual(session.get.call_count, 1)
        self.assertEqual(session.get.call_args.kwargs["params"]["queried_location"], "india")
        self.assertEqual(session.get.call_args.kwargs["timeout"], 30)

    def test_missing_optional_fields_and_fallback_url(self):
        data = {"id": 101, "name": "Engineer", "jobDescription": "Build things."}
        crawler, _ = self.crawler([response(data)])
        job = crawler.fetch_job("101")
        self.assertEqual(job.locations, [])
        self.assertIsNone(job.posted_at)
        self.assertIsNone(job.work_site)
        self.assertIsNone(job.requisition_id)
        self.assertEqual(job.job_url, "https://apply.careers.microsoft.com/careers/job/101")

    def test_paginates_by_actual_page_length_and_deduplicates(self):
        crawler, session = self.crawler([
            response({"positions": [{"id": 1}, {"id": 2}], "count": 5}),
            response({"positions": [{"id": 2}, {"id": 3}], "count": 5}),
            response({"positions": [{"id": 4}], "count": 5}),
        ])
        result = list(crawler.search(SearchRequest(max_jobs=10)))
        self.assertEqual(result, ["1", "2", "3", "4"])
        self.assertEqual([call.kwargs["params"]["start"] for call in session.get.call_args_list], [0, 2, 4])

    def test_max_jobs_stops_before_another_page(self):
        crawler, session = self.crawler([response({"positions": [{"id": 1}, {"id": 2}], "count": 50})])
        self.assertEqual(list(crawler.search(SearchRequest(max_jobs=1))), ["1"])
        self.assertEqual(session.get.call_count, 1)

    def test_empty_results(self):
        crawler, _ = self.crawler([response({"positions": [], "count": 0})])
        self.assertEqual(list(crawler.search(SearchRequest())), [])

    def test_absent_count_continues_until_empty_page(self):
        crawler, _ = self.crawler([
            response({"positions": [{"id": 1}]}), response({"positions": []}),
        ])
        self.assertEqual(list(crawler.search(SearchRequest())), ["1"])

    def test_repeated_page_is_reported_instead_of_looping(self):
        crawler, session = self.crawler([
            response({"positions": [{"id": 1}], "count": 10}),
            response({"positions": [{"id": 1}], "count": 10}),
        ])
        with self.assertRaisesRegex(CrawlerError, "no progress"):
            list(crawler.search(SearchRequest()))
        self.assertEqual(session.get.call_count, 2)

    def test_invalid_search_shapes_are_not_mistaken_for_zero_jobs(self):
        for data in ({}, {"positions": {}}, {"positions": [None]}, {"positions": [{}]},
                     {"positions": [], "count": "many"}, {"positions": [], "count": 10}):
            with self.subTest(data=data):
                crawler, _ = self.crawler([response(data)])
                with self.assertRaises(CrawlerError):
                    list(crawler.search(SearchRequest()))

    def test_timeout_http_error_and_invalid_json_have_clear_errors(self):
        bad_http = Mock()
        bad_http.raise_for_status.side_effect = requests.HTTPError(response=Mock(status_code=403))
        bad_json = Mock()
        bad_json.json.side_effect = ValueError("not json")
        cases = [(requests.Timeout(), "Timeout"), (bad_http, "HTTP 403"), (bad_json, "invalid JSON")]
        for failed_response, message in cases:
            with self.subTest(message=message):
                crawler, _ = self.crawler([failed_response])
                with self.assertRaisesRegex(CrawlerError, message):
                    crawler.fetch_job("101")

    def test_api_errors_and_missing_data_are_rejected(self):
        for failed_response in (response(None), response({}, status=500),
                                response({}, error={"message": "unavailable"})):
            crawler, _ = self.crawler([failed_response])
            with self.assertRaises(CrawlerError):
                crawler.fetch_job("101")

    def test_bad_details_are_rejected(self):
        for change in ({"id": 102}, {"jobDescription": ""}, {"name": None},
                       {"postedTs": "yesterday"}, {"postedTs": float("inf")},
                       {"locations": "India"}, {"publicUrl": "javascript:alert(1)"}):
            with self.subTest(change=change):
                crawler, _ = self.crawler([response(details(**change))])
                with self.assertRaises(CrawlerError):
                    crawler.fetch_job("101")

    def test_optional_insights_preserve_names_without_claiming_requirements(self):
        crawler, _ = self.crawler([
            response(details()), response({"insights": {"skills": {"Python": 4}, "titles": {"Engineer": 2}}}),
        ], include_insights=True)
        job = crawler.fetch_job("101")
        self.assertEqual(job.insight_skills, ["Python"])
        self.assertEqual(job.insight_titles, ["Engineer"])

    def test_insight_failure_keeps_job_and_logs_warning(self):
        crawler, _ = self.crawler([response(details()), requests.Timeout()], include_insights=True)
        with self.assertLogs("jobcrawler.crawlers.microsoft", level="WARNING"):
            job = crawler.fetch_job("101")
        self.assertEqual(job.job_id, "101")
        self.assertIsNone(job.insight_skills)

    def test_html_conversion_keeps_text_and_discards_scripts(self):
        self.assertEqual(html_to_text("<p>A&nbsp;&amp; B</p><script>bad()</script><style>x{}</style><p>C<br/>D</p>"),
                         "A & B\nC\nD")

    def test_injected_session_is_not_closed_by_crawler(self):
        crawler, session = self.crawler([])
        crawler.close()
        session.close.assert_not_called()


if __name__ == "__main__":
    unittest.main()
