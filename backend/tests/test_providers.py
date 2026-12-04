"""Synthetic fixtures shaped like the public APIs; these tests never use the network."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from jobcrawler.cli import main
from jobcrawler.crawlers.base import CrawlerError, RateLimitError, RetryableCrawlerError
from jobcrawler.crawlers.microsoft import MicrosoftCrawler
from jobcrawler.providers import CRAWLERS
from jobcrawler.repository import JobRepository
from jobcrawler.service import crawl

NEW_PROVIDERS = {k: CRAWLERS[k] for k in ("oracle", "amazon", "jpmorgan", "goldman_sachs", "amex", "walmart", "uber")}
ORACLE_NAMES = {"oracle", "jpmorgan", "amex", "uber"}


def response(payload):
    result = Mock()
    result.json.return_value = payload
    return result


def search_payload(company, ids, *, total=5, page=0):
    if company in ORACLE_NAMES:
        return {"items": [{"requisitionList": [{"Id": x} for x in ids], "TotalJobsCount": total}]}
    if company == "amazon":
        return {"jobs": [{"id_icims": x} for x in ids], "hits": total}
    if company == "goldman_sachs":
        return {"data": {"roleSearch": {"items": [{"externalSource": {"sourceId": x}} for x in ids],
                                       "totalCount": total}}}
    return {"data": {"jobSearchAssistant": {"tool_messages": [{"status": "success", "artifact": {
        "status": "success", "jobs": [{"job_id": x} for x in ids], "total_jobs": total,
        "job_page_number": page, "page_size": 10, "refined_query": "refined search",
        "filters": "country == 'IN'", "future_roles": [{"job_id": "NOT-A-CURRENT-JOB"}],
    }}]}}}


def detail_payload(company, job_id="1"):
    if company in ORACLE_NAMES:
        return {"items": [{"Id": job_id, "RequisitionId": 9999, "Title": "Engineer",
                           "ExternalDescriptionStr": "<p>Build &amp; test.</p>",
                           "ExternalResponsibilitiesStr": "<p>Review code.</p>",
                           "ExternalQualificationsStr": "<p>Python.</p>",
                           "ExternalPostedStartDate": "2026-09-21T12:30:00+05:30",
                           "PrimaryLocation": "Bengaluru, India",
                           "secondaryLocations": [{"Name": "Hyderabad, India"}],
                           "WorkplaceType": "Hybrid", "JobSchedule": "Full time"}]}
    if company == "amazon":
        return {"jobs": [{"id_icims": job_id, "id": "different-uuid", "title": "Engineer",
                          "description": "<p>Build &amp; test.</p>", "basic_qualifications": "Python.",
                          "preferred_qualifications": "SQL.", "posted_date": "September 21, 2026",
                          "job_path": f"/en/jobs/{job_id}/engineer", "job_schedule_type": "full-time",
                          "locations": ['{"location":"Bengaluru, India","type":"ONSITE"}',
                                        '{"location":"Hyderabad, India","type":"ONSITE"}']}]}
    if company == "goldman_sachs":
        return {"data": {"role": {"externalSource": {"sourceId": job_id}, "roleId": job_id + "_MID_CAREER",
                                  "jobTitle": "Engineer", "descriptionHtml": "<p>Build &amp; test.</p>",
                                  "locations": [{"city": "Bengaluru", "country": "India"}],
                                  "division": "Engineering", "status": "POSTED", "applyActive": True}}}
    return {"data": {"bulkUnifiedJobDetails": [{"jobId": job_id, "jobPostingTitle": "Engineer",
              "jobPostingDescription": "<p>Build &amp; test.</p>", "description": "Duplicate overview",
              "minimumQualification": ["Duplicate qualifications"], "active": False,
              "requisitionStatus": {"id": "OPEN"}, "jobPostingStartDate": "2026-09-21T07:00:00Z",
              "primaryLocation": {"city": "Bengaluru", "country": "India"},
              "employmentTypes": [{"value": "Full time"}]}]}}


class ProviderTests(unittest.TestCase):
    def crawler(self, company, payloads, **kwargs):
        session = Mock(spec=requests.Session)
        session.request.side_effect = [response(p) if isinstance(p, dict) else p for p in payloads]
        crawler = NEW_PROVIDERS[company](session=session, request_delay=0, **kwargs)
        return crawler, session

    def test_all_adapters_map_complete_details_and_preserve_identity(self):
        for company in NEW_PROVIDERS:
            with self.subTest(company=company):
                crawler, _ = self.crawler(company, [detail_payload(company)])
                job = crawler.fetch_job("1")
                self.assertEqual((job.company, job.job_id, job.requisition_id), (company, "1", "1"))
                self.assertIn("Build & test.", job.description)
                self.assertNotIn("<p>", job.description)
                self.assertTrue(job.locations)
                self.assertIsNone(job.insight_skills)
                if company in ORACLE_NAMES | {"walmart"}:
                    self.assertEqual(job.posted_at, "2026-09-21T07:00:00+00:00")
                else:
                    self.assertIsNone(job.posted_at)
                    if company == "amazon":
                        self.assertEqual(job.posted_on, "2026-09-21")
                if company == "walmart":
                    self.assertNotIn("Duplicate", job.description)

    def test_all_adapters_paginate_deduplicate_and_stop_at_limit(self):
        for company in NEW_PROVIDERS:
            with self.subTest(company=company):
                crawler, session = self.crawler(company, [search_payload(company, ["1", "2"]),
                    search_payload(company, ["2", "3"], page=1), search_payload(company, ["4"], page=2)])
                self.assertEqual(list(crawler.search(crawler.search_request(max_jobs=4))), ["1", "2", "3", "4"])
                calls = session.request.call_args_list
                self.assertEqual(len(calls), 3)
                if company in ORACLE_NAMES:
                    self.assertIn("offset=2", calls[1].kwargs["params"]["finder"])
                elif company == "amazon":
                    self.assertEqual(calls[1].kwargs["params"]["offset"], 2)
                elif company == "goldman_sachs":
                    self.assertEqual(calls[1].kwargs["json"]["variables"]["searchQueryInput"]["page"]["pageNumber"], 1)
                else:
                    a, b = [c.kwargs["json"]["variables"]["chatRequest"] for c in calls[:2]]
                    self.assertEqual(a["thread_id"], b["thread_id"])
                    self.assertNotIn("refined_query", a["context"]["job_search_context"])
                    self.assertEqual(b["context"]["job_search_context"]["refined_query"], "refined search")
                    self.assertEqual(b["context"]["job_search_context"]["job_page"], 1)

    def test_empty_search_and_repeated_pages_are_distinct(self):
        for company in NEW_PROVIDERS:
            with self.subTest(company=company):
                crawler, _ = self.crawler(company, [search_payload(company, [], total=0)])
                self.assertEqual(list(crawler.search()), [])
                crawler, _ = self.crawler(company, [search_payload(company, ["1"]),
                                                     search_payload(company, ["1"], page=1)])
                with self.assertRaisesRegex(CrawlerError, "no progress"):
                    list(crawler.search())
                crawler, _ = self.crawler(company, [search_payload(company, [])])
                with self.assertRaisesRegex(CrawlerError, "before its reported count"):
                    list(crawler.search())

    def test_invalid_shapes_and_mismatched_details_are_not_success(self):
        for company in NEW_PROVIDERS:
            for payload in ({}, {"errors": [{"message": "upstream failed"}]}, detail_payload(company, "2")):
                with self.subTest(company=company, payload=payload):
                    crawler, _ = self.crawler(company, [payload])
                    with self.assertRaises(CrawlerError):
                        crawler.fetch_job("1")
            crawler, _ = self.crawler(company, [{}])
            with self.assertRaises(CrawlerError):
                list(crawler.search())

    def test_partial_failure_preserves_valid_jobs_for_every_provider(self):
        for company in NEW_PROVIDERS:
            with self.subTest(company=company), JobRepository(":memory:") as repository:
                crawler, _ = self.crawler(company, [search_payload(company, ["1", "2"], total=2),
                                                    detail_payload(company), {"errors": ["gone"]}])
                result = crawl(crawler, repository, crawler.search_request())
                self.assertEqual(result.status, "partial")
                self.assertEqual([x.job.job_id for x in result.jobs], ["1"])
                self.assertEqual(result.errors[0].job_id, "2")

    def test_http_rate_limits_and_invalid_json_are_explicit(self):
        rate_limited = Mock()
        rate_limited.raise_for_status.side_effect = requests.HTTPError(
            response=Mock(status_code=429, headers={"Retry-After": "17"}))
        crawler, _ = self.crawler("amazon", [rate_limited])
        with self.assertRaises(RateLimitError) as error:
            crawler.fetch_job("1")
        self.assertEqual(error.exception.retry_after, 17)
        bad_json = Mock()
        bad_json.json.side_effect = ValueError("bad JSON")
        crawler, _ = self.crawler("oracle", [bad_json])
        with self.assertRaisesRegex(CrawlerError, "invalid JSON"):
            crawler.fetch_job("1")
        crawler, _ = self.crawler("amex", [requests.Timeout()])
        with self.assertRaisesRegex(CrawlerError, "Timeout"):
            list(crawler.search())
        crawler, _ = self.crawler("walmart", [{"errors": [{"extensions": {"statusCode": 429}}]}])
        with self.assertRaises(RateLimitError):
            crawler.fetch_job("1")
        crawler, _ = self.crawler("walmart", [{"errors": [{"statusCode": 404}]}])
        with self.assertRaisesRegex(CrawlerError, "unavailable, 404"):
            crawler.fetch_job("1")

    def test_missing_optional_fields_and_malformed_required_fields(self):
        cases = {
            "oracle": {"items": [{"Id": "1", "Title": "Engineer", "ExternalDescriptionStr": "Build.",
                                   "secondaryLocations": None}]},
            "amazon": {"jobs": [{"id_icims": "1", "title": "Engineer", "description": "Build.",
                                  "job_path": "/en/jobs/1/engineer"}]},
            "goldman_sachs": {"data": {"role": {"externalSource": {"sourceId": "1"},
                             "jobTitle": "Engineer", "descriptionHtml": "Build.", "locations": None}}},
            "walmart": {"data": {"bulkUnifiedJobDetails": [{"jobId": "1", "title": "Engineer",
                                                               "description": "Build."}]}},
        }
        for company, payload in cases.items():
            with self.subTest(company=company):
                crawler, _ = self.crawler(company, [payload])
                job = crawler.fetch_job("1")
                self.assertEqual(job.locations, [])
                self.assertIsNone(job.posted_at)
        payload = detail_payload("amazon")
        payload["jobs"][0]["locations"] = ["not json"]
        crawler, _ = self.crawler("amazon", [payload])
        with self.assertRaisesRegex(CrawlerError, "location JSON"):
            crawler.fetch_job("1")

    def test_walmart_ignores_future_roles_but_rejects_failed_search_tools(self):
        payload = search_payload("walmart", [], total=0)
        crawler, _ = self.crawler("walmart", [payload])
        self.assertEqual(list(crawler.search()), [])
        payload["data"]["jobSearchAssistant"]["tool_messages"][0]["status"] = "error"
        crawler, _ = self.crawler("walmart", [payload])
        with self.assertRaisesRegex(CrawlerError, "tool reported"):
            list(crawler.search())

    def test_configuration_is_isolated_and_limits_are_honored(self):
        for company in NEW_PROVIDERS:
            with self.subTest(company=company):
                settings = {"query": "Python", "location": "", "max_jobs": 1}
                crawler, session = self.crawler(company, [search_payload(company, ["1", "2"])], parameters=settings)
                settings["query"] = "changed externally"
                self.assertEqual(crawler.search_request().query, "Python")
                self.assertEqual(list(crawler.search()), ["1"])
                self.assertEqual(session.request.call_count, 1)
                crawler.close()
                session.close.assert_not_called()
                crawler, _ = self.crawler(company, [search_payload(company, ["1"])], parameters={"max_pages": 1})
                with self.assertRaisesRegex(CrawlerError, "max_pages"):
                    list(crawler.search())
                crawler, session = self.crawler(company, [])
                with self.assertRaisesRegex(CrawlerError, "include_remote=False"):
                    list(crawler.search(crawler.search_request(include_remote=False)))
                session.request.assert_not_called()

    def test_oracle_count_mismatch_preserves_available_jobs_as_a_warning(self):
        ids = ["1", "2", "3", "4", "5"]
        payloads = [search_payload("oracle", ids, total=6)]
        payloads += [detail_payload("oracle", job_id) for job_id in ids]
        payloads += [search_payload("oracle", [], total=6)]
        crawler, session = self.crawler("oracle", payloads)
        with JobRepository(":memory:") as repository:
            result = crawl(crawler, repository, crawler.search_request())
            self.assertEqual(result.status, "complete")
            self.assertEqual(result.counts["saved"], 5)
            self.assertEqual(result.errors, [])
            self.assertIn("reported 6 results but ended after 5", result.warnings[0])
            self.assertIn("coverage may be incomplete", result.to_dict()["warnings"][0])
            self.assertFalse(result.scan_limit_reached)
        self.assertIn("offset=5", session.request.call_args.kwargs["params"]["finder"])
        session.request.side_effect = [response(search_payload("oracle", [], total=0))]
        self.assertEqual(list(crawler.search()), [])
        self.assertEqual(crawler.warnings, [])

    def test_other_oracle_tenants_still_report_truncated_searches_as_errors(self):
        for company in ORACLE_NAMES - {"oracle"}:
            with self.subTest(company=company):
                crawler, _ = self.crawler(company, [search_payload(company, ["1"]),
                                                    search_payload(company, [])])
                with self.assertRaisesRegex(CrawlerError, "before its reported count"):
                    list(crawler.search())
                self.assertEqual(crawler.warnings, [])

    def test_oracle_last_page_http_failure_is_not_downgraded_to_a_warning(self):
        crawler, _ = self.crawler("oracle", [search_payload("oracle", ["1"], total=6),
                                            detail_payload("oracle"), requests.Timeout()])
        with JobRepository(":memory:") as repository:
            result = crawl(crawler, repository, crawler.search_request())
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.counts["saved"], 1)
        self.assertEqual(result.warnings, [])
        self.assertIn("Timeout", result.errors[0].message)

    def test_goldman_recovers_missing_description_from_linked_ats(self):
        for missing in (None, "", "<p> &nbsp; </p>"):
            with self.subTest(description=missing):
                payload = detail_payload("goldman_sachs")
                role = payload["data"]["role"]
                role["descriptionHtml"] = missing
                role["externalSource"]["externalApplicationUrl"] = (
                    "https://hdpc.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/LateralHiring/job/1/apply/email")
                crawler, session = self.crawler("goldman_sachs", [payload, detail_payload("oracle")])
                job = crawler.fetch_job("1")
                self.assertEqual((job.company, job.job_id), ("goldman_sachs", "1"))
                self.assertEqual(job.job_url, "https://higher.gs.com/roles/1")
                self.assertIn("Build & test.", job.description)
                self.assertIn("Review code.", job.description)
                self.assertIn("Python.", job.description)
                self.assertEqual(job.posted_at, "2026-09-21T07:00:00+00:00")
                self.assertEqual(session.request.call_count, 2)
                call = session.request.call_args
                self.assertEqual(call.args, ("GET", "https://hdpc.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"))
                self.assertEqual(call.kwargs["params"]["finder"], "ById;Id=1,siteNumber=LateralHiring")

    def test_goldman_fallback_rejects_unverified_links_without_requesting_them(self):
        valid = "https://hdpc.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/LateralHiring/job/1/apply/email"
        for url in (None, "", "https://[", valid.replace("https:", "http:"),
                    valid.replace("/job/1/", "/job/2/"), valid.replace("/LateralHiring/", "/another/"),
                    valid.replace("hdpc.fa.us2.oraclecloud.com", "attacker.example"),
                    valid.replace("hdpc.fa.us2.oraclecloud.com", "hdpc.fa.us2.oraclecloud.com@attacker.example")):
            with self.subTest(url=url):
                payload = detail_payload("goldman_sachs")
                payload["data"]["role"]["descriptionHtml"] = None
                payload["data"]["role"]["externalSource"]["externalApplicationUrl"] = url
                crawler, session = self.crawler("goldman_sachs", [payload])
                with self.assertRaisesRegex(CrawlerError, "source link"):
                    crawler.fetch_job("1")
                self.assertEqual(session.request.call_count, 1)

    def test_goldman_does_not_save_wrong_or_empty_fallback_details(self):
        empty = {"items": [{"Id": "1", "ExternalDescriptionStr": None}]}
        for linked in (detail_payload("oracle", "wrong-id"), {"items": []}, empty):
            with self.subTest(linked=linked), JobRepository(":memory:") as repository:
                original_crawler, _ = self.crawler("goldman_sachs", [detail_payload("goldman_sachs")])
                original = repository.save(original_crawler.fetch_job("1"))
                payload = detail_payload("goldman_sachs")
                payload["data"]["role"]["descriptionHtml"] = None
                payload["data"]["role"]["externalSource"]["externalApplicationUrl"] = (
                    "https://hdpc.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/LateralHiring/job/1/apply/email")
                crawler, _ = self.crawler("goldman_sachs", [search_payload("goldman_sachs", ["1"], total=1), payload, linked])
                result = crawl(crawler, repository, crawler.search_request())
                self.assertEqual(result.status, "failed")
                self.assertEqual(result.errors[0].job_id, "1")
                saved = repository.get("goldman_sachs", "1")
                self.assertEqual(saved.id, original.id)
                self.assertEqual(saved.job.description, original.job.description)

    def test_goldman_description_does_not_trigger_an_unnecessary_fallback(self):
        crawler, session = self.crawler("goldman_sachs", [detail_payload("goldman_sachs")])
        self.assertTrue(crawler.fetch_job("1").description)
        self.assertEqual(session.request.call_count, 1)

    def test_http_503_preserves_retry_delay_and_stops_the_current_provider(self):
        unavailable = Mock()
        unavailable.raise_for_status.side_effect = requests.HTTPError(
            response=Mock(status_code=503, headers={"Retry-After": "120"}))
        crawler, session = self.crawler("oracle", [search_payload("oracle", ["1", "2", "3"]),
                                                  detail_payload("oracle"), unavailable])
        with JobRepository(":memory:") as repository:
            result = crawl(crawler, repository, crawler.search_request())
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.counts["saved"], 1)
        self.assertEqual(result.attempted_count, 2)
        self.assertEqual(result.retry_after, 120)
        self.assertEqual(session.request.call_count, 3)
        self.assertIn("temporarily unavailable (HTTP 503)", result.errors[0].message)

    def test_adobe_search_503_is_explicit_and_retries_are_bounded(self):
        session = Mock(spec=requests.Session)
        failed = Mock()
        failed.raise_for_status.side_effect = requests.HTTPError(response=Mock(status_code=503, headers={}))
        session.request.return_value = failed
        with CRAWLERS["adobe"](session=session, request_delay=0) as crawler:
            with self.assertRaisesRegex(RetryableCrawlerError, "HTTP 503") as error:
                list(crawler.search())
            self.assertEqual(error.exception.retry_after, 60)
        with CRAWLERS["adobe"]() as crawler:
            retry = crawler.session.get_adapter("https://").max_retries
            self.assertEqual(retry.total, 3)
            self.assertIn(503, retry.status_forcelist)
            self.assertIn("POST", retry.allowed_methods)
            self.assertTrue(retry.respect_retry_after_header)

    def test_nested_parameters_keep_defaults_and_validate_typoes(self):
        crawler, _ = self.crawler("goldman_sachs", [], parameters={"search_params": {"page": {"pageSize": 3}}})
        self.assertEqual(crawler.parameters["search_params"]["page"], {"pageSize": 3, "pageNumber": 0})
        for company, cls in CRAWLERS.items():
            with self.subTest(company=company), self.assertRaises(ValueError):
                cls(parameters={"qurey": "typo"})

    def test_microsoft_editable_parameters_and_request_precedence(self):
        session = Mock(spec=requests.Session)
        session.get.return_value = response({"status": 200, "data": {"positions": [{"id": 1}], "count": 21}})
        crawler = MicrosoftCrawler(session=session, request_delay=0, parameters={"query": "Python", "max_jobs": 1,
                                    "search_params": {"start": 20, "sort_by": "relevance"}})
        self.assertEqual(list(crawler.search(crawler.search_request(query="Java"))), ["1"])
        params = session.get.call_args.kwargs["params"]
        self.assertEqual((params["query"], params["start"], params["sort_by"]), ("Java", 20, "relevance"))

    def test_cli_parameter_file_and_flags_without_network_or_database(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "experiment.json"
            path.write_text(json.dumps({"query": "Python", "location": "", "max_jobs": 3,
                                       "search_params": {"result_limit": 2}}), encoding="utf-8")
            output = io.StringIO()
            with patch("requests.Session.request") as network, redirect_stdout(output):
                code = main(["--company", "amazon", "--params-file", str(path), "--query", "Java",
                             "--show-params", "--db", str(Path(directory) / "must-not-exist.sqlite3")])
            self.assertEqual(code, 0)
            settings = json.loads(output.getvalue())
            self.assertEqual((settings["query"], settings["location"], settings["max_jobs"]), ("Java", "", 3))
            self.assertEqual(settings["search_params"]["result_limit"], 2)
            network.assert_not_called()
            self.assertFalse((Path(directory) / "must-not-exist.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
