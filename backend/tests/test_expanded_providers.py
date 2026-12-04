"""Offline fixtures based on observed public response structures, without copied job data."""

import json
import sqlite3
import tempfile
import time
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import requests

from jobcrawler.checks import CheckRunner
from jobcrawler.models import SearchRequest
from jobcrawler.crawlers.base import CrawlerError, RateLimitError
from jobcrawler.providers import CRAWLERS
from jobcrawler.repository import JobRepository
from jobcrawler.service import crawl

WORKDAY = ("visa", "adobe", "wells_fargo", "mastercard", "ebay")
GREENHOUSE = ("stripe", "airbnb")
EXPANDED = (*WORKDAY, *GREENHOUSE, "atlassian", "uber", "servicenow", "meta", "rippling", "netflix")
RIP_ID = "00000000-0000-4000-8000-000000000001"


def response(value):
    r = Mock()
    r.json.return_value = value
    r.text = value if isinstance(value, str) else json.dumps(value)
    return r


def workday_list(ids, total=None, facets=None):
    return {"total": len(ids) if total is None else total,
            "jobPostings": [{"title": "Engineer", "bulletFields": [x],
                             "externalPath": f"/job/Bangalore/Engineer_{x}", "locationsText": "Bangalore"} for x in ids],
            "facets": facets or []}


def workday_detail(company, job_id="REQ1"):
    cls = CRAWLERS[company]
    return {"jobPostingInfo": {
        "id": "different-internal-id", "jobReqId": job_id, "title": "Engineer",
        "jobDescription": "<p>Build &amp; test.</p>", "startDate": "2026-09-22",
        "location": "Bangalore", "additionalLocations": ["Noida"],
        "country": {"descriptor": "India"}, "canApply": True, "posted": True,
        "timeType": "Full time", "remoteType": "Hybrid",
        "externalUrl": f"https://{cls.HOST}/{cls.SITE}/job/Bangalore/Engineer_{job_id}",
    }}


def greenhouse_detail(company, job_id=1):
    host = "stripe.com" if company == "stripe" else "careers.airbnb.com"
    return {"id": job_id, "internal_job_id": 9999, "title": "Software Engineer", "requisition_id": "REQ1",
            "location": {"name": "Bengaluru"}, "absolute_url": f"https://{host}/jobs/{job_id}",
            "first_published": "2026-09-01T09:00:00-04:00", "updated_at": "2026-09-22T09:00:00Z",
            "content": "&lt;p&gt;Build &amp;amp; test.&lt;/p&gt;",
            "metadata": [{"name": "Workplace Type", "value": "Hybrid"}],
            "departments": [{"name": "Engineering"}]}


def atlassian_record(job_id=1):
    return {"id": job_id, "title": "Software Engineer", "locations": ["Remote - India"], "category": "Engineering",
            "overview": "<p>Build &amp; test.</p>", "responsibilities": "Review.", "qualifications": "Python.",
            "compensation": "Benefits.", "portalJobPost": {"id": job_id, "updatedDate": "2026-09-22 12:00 AM",
                "portalUrl": f"https://careers-apac-atlassian.icims.com/jobs/{job_id}/engineer/job"}}


def netflix_detail(job_id=1):
    return {"id": job_id, "name": "Engineer", "display_job_id": "JR1", "job_description": "<p>Build &amp; test.</p>",
            "locations": ["Mumbai,India"], "department": "Engineering", "t_create": 1789430400,
            "isPrivate": False, "canonicalPositionUrl": f"https://explore.jobs.netflix.net/careers/job/{job_id}"}


def meta_page(job_id="1", title="Software Engineer", country="IN"):
    record = {"@type": "JobPosting", "title": title, "description": "<p>Build &amp; test.</p>",
              "datePosted": "2026-09-01T09:00:00-07:00", "validThrough": "2099-09-22T00:00:00Z",
              "responsibilities": "Build&nbsp;Review", "qualifications": "Python&nbsp;SQL",
              "jobLocation": [{"name": "Bengaluru", "address": {"addressCountry": country}}],
              "employmentType": "Full-time"}
    return (f'<link rel="canonical" href="https://www.metacareers.com/profile/job_details/{job_id}/" />'
            + '<script type="application/ld+json">' + json.dumps(record) + '</script>')


def sitemap(ids):
    return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(
        f'<url><loc>https://www.metacareers.com/profile/job_details/{x}/</loc></url>' for x in ids) + '</urlset>'


def rippling_page(job_id=RIP_ID):
    data = {"props": {"pageProps": {"apiData": {"jobPost": {
        "uuid": job_id, "name": "Software Engineer", "description": {"company": "<p>Build &amp; test.</p>", "role": "Python."},
        "workLocations": ["Bangalore, India"], "department": {"name": "Engineering"},
        "employmentType": {"id": "Salaried, full-time", "label": "SALARIED_FT"},
        "createdOn": "2026-09-01T09:00:00-07:00", "url": f"https://ats.rippling.com/rippling/jobs/{job_id}",
        "unlistedFromSearch": False, "activeJobApplication": {"must_not_be_stored": True},
    }}}}}
    return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(data) + '</script>'


class ExpandedProviderTests(unittest.TestCase):
    def crawler(self, company, values, parameters=None):
        session = Mock(spec=requests.Session)
        session.request.side_effect = [response(v) for v in values]
        crawler = CRAWLERS[company](session=session, request_delay=0, parameters=parameters)
        return crawler, session

    def test_all_thirteen_have_independent_editable_defaults(self):
        self.assertEqual(len(EXPANDED), 13)
        for name in EXPANDED:
            with self.subTest(company=name):
                crawler, _ = self.crawler(name, [], {"query": "Python", "max_jobs": 3})
                self.assertEqual(crawler.search_request().query, "Python")
                self.assertEqual(crawler.search_request().max_jobs, 3)
                self.assertEqual(crawler.search_request(query="Java").query, "Java")
                self.assertNotEqual(CRAWLERS[name].DEFAULT_PARAMETERS["query"], "Python")

    def test_workday_resolves_nested_facets_and_preserves_public_id(self):
        for name in WORKDAY:
            with self.subTest(company=name):
                key = "Location_Country" if name == "ebay" else "locationCountry"
                facet = [{"facetParameter": "locationMainGroup", "values": [
                    {"facetParameter": key, "values": [{"descriptor": "India", "id": "IN-ID"}]},
                ]}]
                crawler, session = self.crawler(name, [workday_list(["REQ1"], facets=facet),
                    workday_list(["REQ1"]), workday_detail(name)], {"max_jobs": 1})
                self.assertEqual(list(crawler.search()), ["REQ1"])
                job = crawler.fetch_job("REQ1")
                self.assertEqual((job.job_id, job.requisition_id), ("REQ1", "REQ1"))
                self.assertEqual(job.description, "Build & test.")
                self.assertEqual(job.locations, ["Bangalore, India", "Noida, India"])
                self.assertIsNone(job.posted_at)
                self.assertEqual(job.posted_on, "2026-09-22")
                self.assertEqual(session.request.call_args_list[1].kwargs["json"]["appliedFacets"], {key: ["IN-ID"]})

    def test_workday_location_facet_fallback_and_unmatched_location(self):
        facet = [{"facetParameter": "locations", "values": [
            {"descriptor": "Pune, India", "id": "PUNE"}, {"descriptor": "London", "id": "LONDON"}]}]
        crawler, session = self.crawler("mastercard", [workday_list(["REQ1"], facets=facet), workday_list(["REQ1"])])
        self.assertEqual(list(crawler.search()), ["REQ1"])
        self.assertEqual(session.request.call_args.kwargs["json"]["appliedFacets"], {"locations": ["PUNE"]})
        crawler, session = self.crawler("mastercard", [workday_list(["REQ1"], facets=facet)], {"location": "Atlantis"})
        self.assertEqual(list(crawler.search()), [])
        self.assertEqual(session.request.call_count, 1)

    def test_workday_pagination_standalone_lookup_and_bad_details(self):
        crawler, session = self.crawler("visa", [workday_list(["REQ1", "REQ2"], 4), workday_list(["REQ2", "REQ3"], 4)], {"location": ""})
        self.assertEqual(list(crawler.search()), ["REQ1", "REQ2", "REQ3"])
        self.assertEqual(session.request.call_args.kwargs["json"]["offset"], 2)
        crawler, _ = self.crawler("adobe", [workday_list(["REQ1"]), workday_detail("adobe")])
        self.assertEqual(crawler.fetch_job("REQ1").job_id, "REQ1")
        crawler, _ = self.crawler("adobe", [workday_list(["REQ1"]), workday_detail("adobe", "WRONG")])
        with self.assertRaises(CrawlerError):
            crawler.fetch_job("REQ1")
        crawler, session = self.crawler("visa", [], {"search_params": {"limit": 21}})
        with self.assertRaises(ValueError):
            list(crawler.search())
        session.request.assert_not_called()

    def test_greenhouse_complete_feed_local_filters_and_publication_date(self):
        for name in GREENHOUSE:
            with self.subTest(company=name):
                job = greenhouse_detail(name)
                prospect = {**job, "id": 2, "internal_job_id": None}
                other = {**job, "id": 3, "location": {"name": "London"}}
                feed = {"jobs": [job, job, prospect, other], "meta": {"total": 4}}
                crawler, session = self.crawler(name, [feed, job])
                self.assertEqual(list(crawler.search()), ["1"])
                normalized = crawler.fetch_job("1")
                self.assertEqual(normalized.description, "Build & test.")
                self.assertEqual(normalized.posted_at, "2026-09-01T13:00:00+00:00")
                self.assertEqual(normalized.employer_updated_at, "2026-09-22T09:00:00+00:00")
                self.assertEqual(normalized.work_location, "Hybrid")
                self.assertEqual(session.request.call_count, 2)

    def test_greenhouse_truncated_feeds_and_identity_errors_are_explicit(self):
        crawler, _ = self.crawler("stripe", [{"jobs": [], "meta": {"total": 3}}])
        with self.assertRaisesRegex(CrawlerError, "incomplete"):
            list(crawler.search())
        for value in ({}, greenhouse_detail("stripe", 2)):
            crawler, _ = self.crawler("stripe", [value])
            with self.assertRaises(CrawlerError):
                crawler.fetch_job("1")

    def test_atlassian_uses_full_feed_and_regional_public_urls(self):
        crawler, session = self.crawler("atlassian", [[atlassian_record(), atlassian_record()]])
        self.assertEqual(list(crawler.search()), ["1"])
        job = crawler.fetch_job("1")
        self.assertIn("Python.", job.description)
        self.assertIn("careers-apac-atlassian", job.job_url)
        self.assertEqual(job.employer_updated_on, "2026-09-22")
        self.assertIsNone(job.posted_at)
        self.assertEqual(session.request.call_count, 1)
        with self.assertRaises(CrawlerError):
            crawler.fetch_job("missing")

    def test_servicenow_paginates_with_country_and_full_description(self):
        detail = {"id": "1", "refNumber": "JB1", "name": "Engineer", "releasedDate": "2026-09-22T09:00:00Z",
                  "jobAd": {"sections": {"jobDescription": {"text": "<p>Build &amp; test.</p>"},
                                           "qualifications": {"text": "Python."}}},
                  "postingUrl": "https://jobs.smartrecruiters.com/ServiceNow/1-engineer",
                  "location": {"fullLocation": "Hyderabad, India", "hybrid": True},
                  "typeOfEmployment": {"label": "Full-time"}}
        crawler, session = self.crawler("servicenow", [
            {"content": [{"id": "1"}], "totalFound": 2}, {"content": [{"id": "2"}], "totalFound": 2}, detail])
        self.assertEqual(list(crawler.search()), ["1", "2"])
        params = session.request.call_args_list[1].kwargs["params"]
        self.assertEqual((params["country"], params["offset"]), ("in", 1))
        job = crawler.fetch_job("1")
        self.assertEqual((job.requisition_id, job.work_location), ("JB1", "hybrid"))
        self.assertIn("Python.", job.description)

    def test_netflix_has_its_own_search_and_detail_shape(self):
        crawler, session = self.crawler("netflix", [
            {"positions": [{"id": 1}], "count": 2}, {"positions": [{"id": 2}], "count": 2}, netflix_detail()])
        self.assertEqual(list(crawler.search()), ["1", "2"])
        self.assertEqual(session.request.call_args_list[1].kwargs["params"]["start"], 1)
        job = crawler.fetch_job("1")
        self.assertEqual(job.requisition_id, "JR1")
        self.assertIsNone(job.posted_at)
        self.assertIn("/api/apply/v2/jobs/1", session.request.call_args.args[1])
        private = {**netflix_detail(), "isPrivate": True}
        crawler, _ = self.crawler("netflix", [private])
        with self.assertRaises(CrawlerError):
            crawler.fetch_job("1")

    def test_meta_sitemap_filters_and_reuses_details_without_graphql(self):
        crawler, session = self.crawler("meta", [sitemap(["1", "1", "2"]), meta_page(), meta_page("2", "Designer")])
        self.assertEqual(list(crawler.search()), ["1"])
        job = crawler.fetch_job("1")
        self.assertEqual(job.locations, ["Bengaluru, India"])
        self.assertEqual(job.posted_at, "2026-09-01T16:00:00+00:00")
        self.assertIn("Responsibilities\nBuild\nReview", job.description)
        self.assertEqual(session.request.call_count, 3)
        self.assertTrue(all(c.args[0] == "GET" for c in session.request.call_args_list))

    def test_meta_scan_budget_is_a_warning_and_next_check_can_resume(self):
        crawler, _ = self.crawler("meta", [sitemap(["1", "2"]), meta_page()], {"max_scan_jobs": 1})
        with JobRepository(":memory:") as repo:
            result = crawl(crawler, repo, crawler.search_request())
        self.assertEqual(result.status, "complete")
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(result.errors, [])
        self.assertTrue(result.scan_limit_reached)
        self.assertIn("1 sitemap entries remain", result.warnings[0])
        self.assertEqual(result.scan_progress, {"examined": 1, "total": 2, "remaining": 1, "limit": 1})
        next_crawler, session = self.crawler("meta", [sitemap(["1", "2"]), meta_page("2")], {"max_scan_jobs": 1})
        next_crawler.search_state = crawler.search_state
        self.assertEqual(list(next_crawler.search()), ["2"])
        self.assertIn("job_details/2/", session.request.call_args.args[1])
        self.assertFalse(next_crawler.scan_limit_reached)
        self.assertEqual(next_crawler.search_state["remaining_ids"], [])
        # A completed pass starts again so existing jobs can be refreshed.
        final, _ = self.crawler("meta", [sitemap(["1", "2"]), meta_page()], {"max_scan_jobs": 1})
        final.search_state = next_crawler.search_state
        self.assertEqual(list(final.search()), ["1"])

    def test_meta_no_matches_still_records_coverage_and_progress(self):
        crawler, session = self.crawler("meta", [sitemap(["1", "2"]), meta_page(country="US")], {"max_scan_jobs": 1})
        with JobRepository(":memory:") as repo:
            result = crawl(crawler, repo, crawler.search_request())
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.counts["checked"], 0)
        self.assertEqual(result.scan_progress["examined"], 1)
        self.assertTrue(result.scan_limit_reached)
        self.assertTrue(result.warnings)
        self.assertEqual(crawler.search_state["remaining_ids"], ["2"])
        self.assertEqual(session.request.call_count, 2)

    def test_meta_resume_handles_reordered_removed_and_new_sitemap_ids(self):
        crawler, session = self.crawler("meta", [sitemap(["3", "4", "1"]), meta_page("4"), meta_page("3")], {"max_scan_jobs": 2})
        crawler.search_state = {"version": 1, "known_ids": ["1", "2", "3"], "remaining_ids": ["2", "3"]}
        self.assertEqual(list(crawler.search()), ["4", "3"])
        self.assertEqual(crawler.search_state["remaining_ids"], [])
        self.assertEqual(session.request.call_count, 3)
        self.assertEqual(crawler.scan_progress["total"], 3)

    def test_meta_job_limit_advances_before_service_stops_generator(self):
        crawler, session = self.crawler("meta", [sitemap(["1", "2"]), meta_page()], {"max_scan_jobs": 50})
        with JobRepository(":memory:") as repo:
            result = crawl(crawler, repo, crawler.search_request(max_jobs=1))
        self.assertEqual(result.status, "complete")
        self.assertTrue(result.scan_limit_reached)
        self.assertEqual(crawler.search_state["remaining_ids"], ["2"])
        self.assertEqual(session.request.call_count, 2)

    def test_meta_cli_start_index_still_selects_the_requested_slice(self):
        crawler, session = self.crawler("meta", [sitemap(["1", "2"]), meta_page("2")], {"start_index": 1, "max_scan_jobs": 1})
        self.assertEqual(list(crawler.search()), ["2"])
        self.assertIn("job_details/2/", session.request.call_args.args[1])
        crawler, session = self.crawler("meta", [sitemap(["1", "2"])], {"start_index": 3})
        self.assertEqual(list(crawler.search()), [])
        self.assertEqual(session.request.call_count, 1)

    def test_meta_cooldown_retries_same_candidate_but_bad_page_does_not_block_forever(self):
        for error, remaining in [(RateLimitError("Slow down", 30), ["1", "2"]),
                                 (CrawlerError("Invalid page"), ["2"])]:
            with self.subTest(error=error), JobRepository(":memory:") as repo:
                crawler, _ = self.crawler("meta", [sitemap(["1", "2"])])
                crawler.fetch_job = Mock(side_effect=error)
                result = crawl(crawler, repo, crawler.search_request())
                self.assertEqual(result.status, "failed")
                self.assertTrue(result.errors)
                self.assertEqual(crawler.search_state["remaining_ids"], remaining)
                self.assertEqual(result.scan_progress["examined"], 1)

    def test_meta_scan_state_survives_restart_and_searches_are_isolated(self):
        batches = [meta_page("1", country="US"), meta_page("2"), meta_page("1", title="Designer"), meta_page("3")]
        crawlers = []

        def factory():
            crawler, _ = self.crawler("meta", [sitemap(["1", "2", "3"]), batches.pop(0)], {"max_scan_jobs": 1})
            crawlers.append(crawler)
            return crawler

        def finish(runner, company="meta", **overrides):
            request = SearchRequest(**{"query": "Software Engineer", "location": "India", "since_date": "2026-09-21", **overrides})
            check = runner.start(company, request)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                check = runner.get(check["id"])
                if check["status"] != "running":
                    return check
                time.sleep(0.01)
            self.fail("Meta test check did not finish")

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "jobs.sqlite3"
            runner = CheckRunner(database, {"meta": factory})
            try:
                first = finish(runner)
                self.assertEqual(first["status"], "complete")
                self.assertEqual(first["checked"], 0)
                self.assertEqual(first["scan_progress"]["remaining"], 2)
            finally:
                runner.close()
            runner = CheckRunner(database, {"meta": factory})
            try:
                second = finish(runner, "all")
                self.assertEqual(second["status"], "complete")
                self.assertEqual(second["saved_jobs"], [{"company": "meta", "job_id": "2"}])
                self.assertEqual(second["company_results"][0]["scan_progress"]["remaining"], 1)
                changed = finish(runner, query="Designer")
                self.assertEqual(changed["saved_job_ids"], ["1"])
                # Midnight's cutoff and a changed job budget must not restart the source scan.
                continued = finish(runner, max_jobs=1, since_date="2026-09-22")
                self.assertEqual(continued["saved_job_ids"], ["3"])
                self.assertEqual(continued["scan_progress"]["remaining"], 0)
                with runner._connection() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM crawler_search_state").fetchone()[0], 2)
                original_key = runner._search_key(crawlers[0], SearchRequest(query="Software Engineer", location="India"))
                self.assertNotEqual(original_key, runner._search_key(crawlers[0], SearchRequest(query="Software Engineer", location="US")))
                self.assertEqual(original_key, runner._search_key(crawlers[0], SearchRequest(query=" software engineer ", location="india")))
            finally:
                runner.close()

    def test_failed_snapshot_save_does_not_advance_durable_meta_progress(self):
        def factory():
            crawler, _ = self.crawler("meta", [sitemap(["1", "2"]), meta_page()], {"max_scan_jobs": 1})
            return crawler

        request = SearchRequest(query="Software Engineer", location="India")
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "jobs.sqlite3"
            runner = CheckRunner(database, {"meta": factory})
            try:
                check_id = runner._create("meta", request)
                with patch.object(JobRepository, "save", side_effect=sqlite3.OperationalError("test storage failure")), self.assertLogs("jobcrawler.checks", level="ERROR"):
                    failed = runner._run(check_id, "meta", request)
                self.assertEqual(failed["status"], "failed")
                with runner._connection() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM crawler_search_state").fetchone()[0], 0)
                retried = runner._run(runner._create("meta", request), "meta", request)
                self.assertEqual(retried["status"], "complete")
                self.assertEqual(retried["saved_job_ids"], ["1"])
                with runner._connection() as db:
                    state = json.loads(db.execute("SELECT state FROM crawler_search_state").fetchone()[0])
                self.assertEqual(state["remaining_ids"], ["2"])
            finally:
                runner.close()

    def test_meta_error_pages_mismatches_and_expired_posts_fail(self):
        for page in ("<h1>Error</h1>", meta_page("2"), meta_page().replace("2099-09", "2000-09")):
            crawler, _ = self.crawler("meta", [page])
            with self.assertRaises(CrawlerError):
                crawler.fetch_job("1")
        crawler, _ = self.crawler("meta", ["<html>error</html>"])
        with self.assertRaises(CrawlerError):
            list(crawler.search())

    def test_rippling_discovers_public_search_config_filters_and_maps_ats(self):
        data = {"props": {"pageProps": {"data": {"algoliaIndexName": "careers_en-US_production"}}}}
        bootstrap = ('<script src="/_next/static/chunks/pages/_app-test.js"></script>'
                     + '<script id="__NEXT_DATA__">' + json.dumps(data) + '</script>')
        # Synthetic browser-public search configuration, never a real key.
        script = 'let l="EXAMPLE123";d.env.ALGOLIA_ADMIN_API_KEY;let c="' + 'a' * 32 + '"'
        probe = {"nbHits": 3, "facets": {"locationNames": {"Bangalore, India": 2, "London": 1}}}
        page = {"hits": [{"jobId": RIP_ID, "objectID": "location-1"}, {"jobId": RIP_ID, "objectID": "location-2"}],
                "nbHits": 2, "page": 0, "hitsPerPage": 20}
        crawler, session = self.crawler("rippling", [bootstrap, script, probe, page, rippling_page()])
        self.assertEqual(list(crawler.search()), [RIP_ID])
        body = session.request.call_args.kwargs["json"]
        self.assertEqual(body["facetFilters"], [["locationNames:Bangalore, India"]])
        job = crawler.fetch_job(RIP_ID)
        self.assertEqual(job.employment_type, "Salaried, full-time")
        self.assertIsNone(job.posted_at)
        self.assertNotIn("activeJobApplication", job.to_dict())
        self.assertNotIn("X-Algolia-API-Key", crawler.parameters)

    def test_rippling_changed_bootstrap_and_invalid_detail_are_explicit(self):
        crawler, _ = self.crawler("rippling", ["<html>no public data</html>"])
        with self.assertRaises(CrawlerError):
            list(crawler.search())
        crawler, _ = self.crawler("rippling", [rippling_page("00000000-0000-4000-8000-000000000002")])
        with self.assertRaises(CrawlerError):
            crawler.fetch_job(RIP_ID)

    def test_new_json_protocols_preserve_successes_after_detail_errors(self):
        cases = {
            "visa": [workday_list(["REQ1", "REQ2"]), workday_detail("visa"), {}],
            "stripe": [{"jobs": [greenhouse_detail("stripe"), greenhouse_detail("stripe", 2)], "meta": {"total": 2}}, greenhouse_detail("stripe"), {}],
            "netflix": [{"positions": [{"id": 1}, {"id": 2}], "count": 2}, netflix_detail(), {}],
        }
        for company, payloads in cases.items():
            with self.subTest(company=company):
                crawler, _ = self.crawler(company, payloads, {"location": ""})
                with JobRepository(":memory:") as repo:
                    result = crawl(crawler, repo, crawler.search_request())
                self.assertEqual(result.status, "partial")
                self.assertEqual(len(result.jobs), 1)
                self.assertEqual(result.errors[0].stage, "details")


if __name__ == "__main__":
    unittest.main()
