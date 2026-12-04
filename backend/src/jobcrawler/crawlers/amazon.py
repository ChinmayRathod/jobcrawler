"""Amazon's public search API returns both listings and full job details."""

import json
from urllib.parse import urljoin, urlparse

from ..text import html_to_text
from .base import CrawlerError
from .common import source_calendar_date, HttpCrawler, identity, make_job, obj, rows, text, unique
from .parameters import integer

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer II",
    "location": "india",  # Country name/code; use "" with native city/state filters below.
    "include_remote": True,
    "max_jobs": 25,
    "max_pages": 100,
    "timeout": 30,
    "request_delay": 0.25,
    "search_params": {"result_limit": 10, "offset": 0, "sort": "recent"},
    "detail_params": {},
    "country_codes": {"india": "IND", "united states": "USA", "us": "USA", "usa": "USA",
                      "united kingdom": "GBR", "uk": "GBR", "canada": "CAN",
                      "germany": "DEU", "singapore": "SGP", "australia": "AUS"},
}


class AmazonCrawler(HttpCrawler):
    company = "amazon"
    DEFAULT_PARAMETERS = PARAMETERS
    URL = "https://www.amazon.jobs/en/search.json"

    def search(self, request=None):
        request = self._request(request)
        params = self.parameters["search_params"].copy()
        start = integer(params.pop("offset", 0), "search_params.offset")
        integer(params.get("result_limit"), "search_params.result_limit", minimum=1)
        params["base_query"] = request.query
        if request.location.strip():
            country = self.parameters["country_codes"].get(request.location.strip().casefold())
            if country is None and len(request.location) == 3 and request.location.isalpha():
                country = request.location.upper()
            if country is None:
                raise CrawlerError("Amazon location must be a configured country or ISO3 code. "
                                   "For cities, set location='' and search_params['normalized_city_name[]'].")
            params["normalized_country_code[]"] = country

        def page(offset):
            data = self._json("GET", self.URL, params={**params, "offset": offset})
            return data.get("jobs"), data.get("hits")

        yield from self._paginate(request, page, lambda x: x.get("id_icims"), start=start)

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        data = self._json("GET", self.URL, params={
            **self.parameters["detail_params"], "job_id_icims[]": job_id, "result_limit": 1,
        })
        jobs = rows(data.get("jobs"))
        if len(jobs) != 1 or identity(jobs[0].get("id_icims")) != job_id:
            raise CrawlerError(f"Amazon job {job_id} is unavailable or has a mismatched ID")
        d = jobs[0]
        locations = d.get("locations") or []
        if not isinstance(locations, list):
            raise CrawlerError("Amazon returned invalid locations")
        parsed = []
        for item in locations:
            try:
                parsed.append(obj(json.loads(item) if isinstance(item, str) else item, "location"))
            except ValueError as exc:
                raise CrawlerError("Amazon returned invalid location JSON") from exc
        work_types = {text(x.get("type")) for x in parsed}
        work_type = next(iter(work_types)) if len(work_types) == 1 else None
        description = text(d.get("description"))
        if not description:
            raise CrawlerError("Amazon returned no full job description")
        descriptions = [description]
        for key, heading in [("basic_qualifications", "Basic qualifications"),
                             ("preferred_qualifications", "Preferred qualifications")]:
            section = text(d.get(key))
            if section:
                descriptions.extend([heading, section])
        path = text(d.get("job_path"))
        if not path:
            raise CrawlerError("Amazon returned no public job path")
        url = urljoin("https://www.amazon.jobs", path)
        if urlparse(url).scheme != "https" or urlparse(url).hostname not in {"amazon.jobs", "www.amazon.jobs"}:
            raise CrawlerError("Amazon returned an invalid public job URL")
        return make_job(
            company=self.company, job_id=job_id, requisition_id=job_id, title=text(d.get("title")),
            description=html_to_text("\n".join(descriptions)), job_url=url,
            # posted_date has no time or zone. Do not invent a UTC timestamp.
            posted_at=None, posted_on=source_calendar_date(d.get("posted_date"), "%B %d, %Y"),
            locations=unique([text(x.get("location")) or text(x.get("locationNonStemming")) for x in parsed]
                             or [text(d.get("location"))]),
            employment_type=text(d.get("job_schedule_type")), profession=text(d.get("job_category")),
            discipline=text(d.get("job_family")),
            work_location={"ONSITE": "onsite", "REMOTE": "remote", "HYBRID": "hybrid"}.get(work_type),
        )
