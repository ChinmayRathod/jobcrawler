"""Atlassian's complete public listings feed includes full descriptions."""

from ..text import html_to_text
from .base import CrawlerError
from .common import source_calendar_date, HttpCrawler, identity, make_job, obj, rows, text
from .public_feeds import matches, public_url, strings

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer", "location": "india", "include_remote": True,
    "max_jobs": 25, "max_pages": 100, "timeout": 30, "request_delay": 0.25,
    "search_params": {}, "detail_params": {},
}


class AtlassianCrawler(HttpCrawler):
    company = "atlassian"
    DEFAULT_PARAMETERS = PARAMETERS
    URL = "https://www.atlassian.com/endpoint/careers/listings"

    def _load(self):
        records = rows(self._json_value("GET", self.URL, params=self.parameters["search_params"]))
        self._jobs = {identity(x.get("id")): x for x in records}

    def search(self, request=None):
        request = self._request(request)
        self._load()
        count = 0
        for job_id, job in self._jobs.items():
            if matches(text(job.get("title")) or "", request.query) and matches("; ".join(strings(job.get("locations"))), request.location):
                yield job_id
                count += 1
                if count >= request.max_jobs:
                    return

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        if not hasattr(self, "_jobs"):
            self._load()
        d = self._jobs.get(job_id)
        if d is None:
            raise CrawlerError(f"Atlassian job {job_id} is unavailable")
        portal = obj(d.get("portalJobPost"), "portalJobPost")
        if identity(portal.get("id")) != job_id:
            raise CrawlerError("Atlassian returned a mismatched portal job ID")
        description = "\n".join(text(d.get(k)) or "" for k in ("overview", "responsibilities", "qualifications", "compensation"))
        return make_job(company=self.company, job_id=job_id, requisition_id=job_id,
                        title=text(d.get("title")), description=html_to_text(description),
                        employer_updated_on=source_calendar_date(portal.get("updatedDate"), "%Y-%m-%d %I:%M %p"),
                        locations=strings(d.get("locations")), department=text(d.get("category")),
                        job_url=public_url(portal.get("portalUrl"), {
                            "globalcareers-atlassian.icims.com", "careers-apac-atlassian.icims.com",
                            "careers-americas.icims.com", "campus-americas.icims.com",
                            "campus-globalcareers-atlassian.icims.com",
                        }))
