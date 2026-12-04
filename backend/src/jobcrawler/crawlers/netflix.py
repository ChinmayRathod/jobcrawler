"""Netflix uses Eightfold's public apply/v2 API, not Microsoft's pcsx API."""

from urllib.parse import quote

from ..text import html_to_text
from .base import CrawlerError
from .common import HttpCrawler, identity, make_job, text
from .parameters import integer
from .public_feeds import public_url, strings

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer", "location": "india", "include_remote": True,
    "max_jobs": 25, "max_pages": 100, "timeout": 30, "request_delay": 0.25,
    "search_params": {"num": 10, "start": 0}, "detail_params": {"hl": "en"},
}


class NetflixCrawler(HttpCrawler):
    company = "netflix"
    DEFAULT_PARAMETERS = PARAMETERS
    URL = "https://explore.jobs.netflix.net/api/apply/v2/jobs"

    def search(self, request=None):
        request = self._request(request)
        params = self.parameters["search_params"].copy()
        start = integer(params.pop("start", 0), "start")
        integer(params.get("num"), "num", minimum=1)
        params.update(domain="netflix.com", query=request.query, location=request.location)

        def page(offset):
            data = self._json("GET", self.URL, params={**params, "start": offset})
            return data.get("positions"), data.get("count")

        yield from self._paginate(request, page, lambda d: d.get("id"), start=start)

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        d = self._json("GET", self.URL + "/" + quote(job_id, safe=""),
                       params={**self.parameters["detail_params"], "domain": "netflix.com"})
        if identity(d.get("id")) != job_id or d.get("isPrivate") is True:
            raise CrawlerError("Netflix returned an unavailable or mismatched public position")
        return make_job(company=self.company, job_id=job_id, requisition_id=text(d.get("display_job_id")),
                        title=text(d.get("name")), description=html_to_text(text(d.get("job_description")) or ""),
                        job_url=public_url(d.get("canonicalPositionUrl"), {"explore.jobs.netflix.net"}),
                        locations=strings(d.get("locations")), department=text(d.get("department")),
                        work_location=text(d.get("work_location_option")))
