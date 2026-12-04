"""Walmart's current public careers search and persisted detail queries."""

import time
import uuid
from copy import deepcopy
from urllib.parse import quote

from ..text import html_to_text
from .base import CrawlerError
from .common import HttpCrawler, identity, make_job, obj, place, rows, text, timestamp, unique
from .parameters import integer

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer II",
    "location": "india",  # India coverage is unverified; set "" to experiment globally.
    "include_remote": True,
    "max_jobs": 25,
    "max_pages": 100,
    "timeout": 45,
    "request_delay": 0.25,
    "search_query_id": "b0467c1f-f578-4261-9280-0ea4614f251c",
    "detail_query_id": "db54b06d-3bde-432b-a303-cf94499f261a",
    "search_params": {
        "locale": "en_US", "direct_search": True, "active_tab": "jobs",
        "job_page": 0, "content_page": 0, "future_roles_page": 0, "management_levels": [],
    },
    "detail_params": {"languageCode": "101", "isExternal": True},
}


class WalmartCrawler(HttpCrawler):
    company = "walmart"
    DEFAULT_PARAMETERS = PARAMETERS
    URL = "https://careers.walmart.com/api/graphql"

    def search(self, request=None):
        request = self._request(request)
        context = deepcopy(self.parameters["search_params"])
        start = integer(context.get("job_page", 0), "job_page")
        thread_id = f"S-{int(time.time() * 1000)}-{uuid.uuid4()}"
        query = request.query + " jobs"
        if request.location.strip():
            query += " in " + request.location.strip()
        # The site currently returns ten open jobs per page; do not invent a page-size parameter.
        def page(number):
            context["job_page"] = number
            data = self._json("POST", self.URL, json={
                "queryId": self.parameters["search_query_id"],
                "variables": {"chatRequest": {
                    "messages": [{"role": "user", "content": [{"type": "text", "text": query}]}],
                    "thread_id": thread_id, "channel": "job_search",
                    "context": {"job_search_context": deepcopy(context)},
                }},
            })
            assistant = obj(obj(data.get("data"), "data").get("jobSearchAssistant"), "jobSearchAssistant")
            tools = rows(assistant.get("tool_messages"), "tool_messages")
            artifacts = [x for x in tools if isinstance(x.get("artifact"), dict)
                         and "total_jobs" in x["artifact"]]
            if len(artifacts) != 1:
                raise CrawlerError("Walmart search is missing its open-job result")
            tool = artifacts[0]
            artifact = tool["artifact"]
            if tool.get("status") != "success" or artifact.get("status") != "success":
                raise CrawlerError("Walmart search tool reported an error")
            if artifact.get("job_page_number") != number:
                raise CrawlerError("Walmart returned a different search page")
            if artifact.get("page_size") != 10:
                raise CrawlerError("Walmart changed its page size; update the pagination mapping")
            for key in ("refined_query", "filters"):
                if key in artifact:
                    context[key] = artifact[key]
            # Never collect future_roles, content_results or AI narrative as current jobs.
            return artifact.get("jobs"), artifact.get("total_jobs")

        yield from self._paginate(request, page, lambda x: x.get("job_id"), start=start, page_size=10)

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        payload = self._json("POST", self.URL, json={
            "queryId": self.parameters["detail_query_id"],
            "variables": {**self.parameters["detail_params"], "jobIds": job_id},
        })
        items = rows(obj(payload.get("data"), "data").get("bulkUnifiedJobDetails"), "bulkUnifiedJobDetails")
        if len(items) != 1 or identity(items[0].get("jobId")) != job_id:
            raise CrawlerError(f"Walmart job {job_id} is unavailable or has a mismatched ID")
        d = items[0]
        status = obj(d.get("requisitionStatus") or {}, "requisitionStatus")
        if status.get("id") not in (None, "OPEN"):
            raise CrawlerError(f"Walmart job {job_id} is no longer open")
        description = text(d.get("jobPostingDescription"))
        if not description:
            parts = [text(d.get("description")) or ""]
            for key in ("minimumQualification", "preferredQualification"):
                values = d.get(key) or []
                if not isinstance(values, list):
                    raise CrawlerError(f"Walmart returned invalid {key}")
                parts.extend(text(x) or "" for x in values)
            description = "\n".join(parts)
        locations = [place(obj(d.get("primaryLocation") or {}, "primaryLocation"))]
        locations.extend(place(x) for x in rows(d.get("additionalLocations") or [], "additionalLocations"))
        employment = unique(text(x.get("value")) for x in rows(d.get("employmentTypes") or [], "employmentTypes"))
        return make_job(
            company=self.company, job_id=job_id, requisition_id=job_id,
            title=text(d.get("jobPostingTitle")) or text(d.get("title")),
            description=html_to_text(description),
            job_url="https://careers.walmart.com/us/en/jobs/" + quote(job_id, safe=""),
            posted_at=timestamp(d.get("jobPostingStartDate")), locations=unique(locations),
            employment_type="; ".join(employment) or None,
        )
