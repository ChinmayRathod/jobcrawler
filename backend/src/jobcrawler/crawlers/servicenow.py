"""ServiceNow's public SmartRecruiters Posting API."""

from urllib.parse import quote

from ..text import html_to_text
from .base import CrawlerError
from .common import HttpCrawler, identity, make_job, obj, rows, text, timestamp, unique
from .parameters import integer
from .public_feeds import public_url

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer", "location": "india", "include_remote": True,
    "max_jobs": 25, "max_pages": 100, "timeout": 30, "request_delay": 0.25,
    "search_params": {"limit": 20, "offset": 0}, "detail_params": {},
    "country_codes": {"india": "in", "united states": "us", "united kingdom": "gb", "canada": "ca"},
}


class ServiceNowCrawler(HttpCrawler):
    company = "servicenow"
    DEFAULT_PARAMETERS = PARAMETERS
    URL = "https://api.smartrecruiters.com/v1/companies/ServiceNow/postings"

    def search(self, request=None):
        request = self._request(request)
        params = self.parameters["search_params"].copy()
        start = integer(params.pop("offset", 0), "offset")
        integer(params.get("limit"), "limit", minimum=1)
        params["q"] = request.query
        if request.location.strip():
            value = request.location.strip().casefold()
            country = self.parameters["country_codes"].get(value)
            if country is None and len(value) == 2 and value.isalpha():
                country = value
            if country is None:
                raise ValueError("ServiceNow location must be a configured country or ISO2 code; use location='' and search_params.city for cities")
            params["country"] = country

        def page(offset):
            data = self._json("GET", self.URL, params={**params, "offset": offset})
            return data.get("content"), data.get("totalFound")

        yield from self._paginate(request, page, lambda d: d.get("id"), start=start)

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        d = self._json("GET", self.URL + "/" + quote(job_id, safe=""), params=self.parameters["detail_params"])
        if identity(d.get("id")) != job_id:
            raise CrawlerError("ServiceNow returned details for a different posting")
        sections = obj(obj(d.get("jobAd"), "jobAd").get("sections"), "sections")
        description = "\n".join(text(obj(sections.get(k) or {}, k).get("text")) or ""
                                for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"))
        location_data = obj(d.get("location"), "location")
        workplace = "remote" if location_data.get("remote") is True else "hybrid" if location_data.get("hybrid") is True else None
        label = lambda name: text(obj(d.get(name) or {}, name).get("label"))
        return make_job(company=self.company, job_id=job_id, requisition_id=text(d.get("refNumber")),
                        title=text(d.get("name")), description=html_to_text(description),
                        job_url=public_url(d.get("postingUrl"), {"jobs.smartrecruiters.com"}),
                        posted_at=timestamp(d.get("releasedDate")),
                        locations=unique([text(location_data.get("fullLocation"))]),
                        department=label("department"), profession=label("function"),
                        employment_type=label("typeOfEmployment"), work_location=workplace)
