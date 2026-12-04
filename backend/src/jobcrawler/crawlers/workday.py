"""Workday's public CXS jobs protocol; tenant configuration lives in each company."""

from copy import deepcopy

from ..text import html_to_text
from .base import CrawlerError
from .common import source_calendar_date, HttpCrawler, identity, make_job, obj, rows, text, unique
from .parameters import integer
from .public_feeds import public_url, strings


def facets(values):
    for facet in rows(values, "facets"):
        nested = rows(facet.get("values"), "facet values")
        if nested and "facetParameter" in nested[0]:
            yield from facets(nested)
        else:
            yield facet


class WorkdayCrawler(HttpCrawler):
    HOST = ""
    TENANT = ""
    SITE = ""

    @property
    def api(self):
        return f"https://{self.HOST}/wday/cxs/{self.TENANT}/{self.SITE}"

    def _record_id(self, record):
        bullets = strings(record.get("bulletFields"), "bulletFields")
        if not bullets:
            raise CrawlerError("Workday listing is missing its requisition number")
        job_id = identity(bullets[0])
        path = text(record.get("externalPath"))
        if not path or not path.startswith("/job/") or ".." in path or "?" in path or "#" in path:
            raise CrawlerError("Workday listing has an invalid detail path")
        if not hasattr(self, "_paths"):
            self._paths = {}
        self._paths[job_id] = path
        return job_id

    def search(self, request=None):
        request = self._request(request)
        body = deepcopy(self.parameters["search_params"])
        offset = integer(body.pop("offset", 0), "offset")
        size = integer(body.get("limit"), "limit", minimum=1)
        if size > 20:
            raise ValueError("Workday limit must be between 1 and 20")
        body["searchText"] = request.query
        applied = obj(body.get("appliedFacets"), "appliedFacets")
        if request.location.strip():
            # Resolve real facet IDs from this tenant and query, including nested country facets.
            probe = self._json("POST", self.api + "/jobs", json={**body, "limit": 1, "offset": 0})
            rows(probe.get("jobPostings"))
            if type(probe.get("total")) is not int or probe["total"] < 0:
                raise CrawlerError("Workday returned an invalid result count")
            if probe.get("total") == 0:
                return
            available = list(facets(probe.get("facets")))
            location = request.location.strip().casefold()
            selected = {}
            for facet in available:
                key = facet.get("facetParameter")
                if key in {"locationCountry", "Location_Country"}:
                    ids = [identity(x.get("id")) for x in facet["values"]
                           if (text(x.get("descriptor")) or "").casefold() == location]
                    if ids:
                        selected = {key: ids}
                        break
            if not selected:
                for facet in available:
                    if facet.get("facetParameter") == "locations":
                        ids = [identity(x.get("id")) for x in facet["values"]
                               if location in (text(x.get("descriptor")) or "").casefold()]
                        if ids:
                            selected = {"locations": ids}
            if not selected:
                return
            applied = {k: v for k, v in applied.items() if k not in {"locations", "locationCountry", "Location_Country"}}
            applied.update(selected)
        body["appliedFacets"] = applied

        def page(start):
            data = self._json("POST", self.api + "/jobs", json={**body, "offset": start})
            return data.get("jobPostings"), data.get("total")

        yield from self._paginate(request, page, self._record_id, start=offset)

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        if job_id not in getattr(self, "_paths", {}):
            # Standalone detail lookup uses the public requisition number, not an internal UUID.
            request = self.search_request(query=job_id, location="", max_jobs=20)
            for candidate in self.search(request):
                if candidate == job_id:
                    break
        path = getattr(self, "_paths", {}).get(job_id)
        if not path:
            raise CrawlerError(f"{self.company} job {job_id} is unavailable")
        payload = self._json("GET", self.api + path, params=self.parameters["detail_params"])
        d = obj(payload.get("jobPostingInfo"), "jobPostingInfo")
        if identity(d.get("jobReqId")) != job_id:
            raise CrawlerError("Workday returned details for a different requisition")
        if d.get("canApply") is False or d.get("posted") is False:
            raise CrawlerError(f"{self.company} job {job_id} is no longer open")
        url = public_url(d.get("externalUrl"), {self.HOST, "wd1.myworkdaysite.com", "wd5.myworkdaysite.com"})
        locations = [text(d.get("location")), *strings(d.get("additionalLocations"))]
        country = text(obj(d.get("country") or {}, "country").get("descriptor"))
        if country:
            locations = [f"{value}, {country}" if value and country.casefold() not in value.casefold() else value for value in locations]
        return make_job(company=self.company, job_id=job_id, requisition_id=job_id,
                        title=text(d.get("title")), description=html_to_text(text(d.get("jobDescription")) or ""),
                        job_url=url, locations=unique(locations), employment_type=text(d.get("timeType")),
                        work_location=text(d.get("remoteType")),
                        # startDate is a calendar date, not a timestamp with a known timezone.
                        posted_at=None, posted_on=source_calendar_date(d.get("startDate")))
