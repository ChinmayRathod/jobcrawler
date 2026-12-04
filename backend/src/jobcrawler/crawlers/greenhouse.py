"""Unauthenticated Greenhouse Job Board GET endpoints for published posts."""

from html import unescape
from urllib.parse import quote

from ..text import html_to_text
from .base import CrawlerError
from .common import HttpCrawler, identity, make_job, obj, rows, text, timestamp, unique
from .public_feeds import matches, public_url


class GreenhouseCrawler(HttpCrawler):
    HOST = "boards-api.greenhouse.io"
    BOARD = ""
    PUBLIC_HOSTS = set()

    @property
    def api(self):
        return f"https://boards-api.greenhouse.io/v1/boards/{self.BOARD}/jobs"

    def search(self, request=None):
        request = self._request(request)
        data = self._json("GET", self.api, params=self.parameters["search_params"])
        jobs = rows(data.get("jobs"))
        total = obj(data.get("meta"), "meta").get("total")
        if type(total) is not int or total != len(jobs):
            raise CrawlerError("Greenhouse board is incomplete or its response format changed")
        seen = set()
        for job in jobs:
            # Prospect/talent-community posts are not current vacancies.
            if job.get("internal_job_id") is None:
                continue
            title = text(job.get("title")) or ""
            location = text(obj(job.get("location"), "location").get("name")) or ""
            aliases = self.parameters["location_aliases"].get(request.location.strip().casefold(), [request.location])
            if not matches(title, request.query) or not any(matches(location, x) for x in aliases):
                continue
            job_id = identity(job.get("id"))
            if job_id not in seen:
                seen.add(job_id)
                yield job_id
                if len(seen) >= request.max_jobs:
                    return

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        d = self._json("GET", self.api + "/" + quote(job_id, safe=""), params=self.parameters["detail_params"])
        if identity(d.get("id")) != job_id or d.get("internal_job_id") is None:
            raise CrawlerError("Greenhouse returned an unavailable or mismatched job post")
        workplace = None
        for field in rows(d.get("metadata") or [], "metadata"):
            if field.get("name") == "Workplace Type":
                workplace = text(field.get("value"))
        return make_job(
            company=self.company, job_id=job_id, requisition_id=text(d.get("requisition_id")),
            title=text(d.get("title")), description=html_to_text(unescape(text(d.get("content")) or "")),
            job_url=public_url(d.get("absolute_url"), self.PUBLIC_HOSTS),
            posted_at=timestamp(d.get("first_published")),
            employer_updated_at=timestamp(d.get("updated_at")),
            locations=unique([text(obj(d.get("location"), "location").get("name"))]),
            department="; ".join(unique(text(x.get("name")) for x in rows(d.get("departments") or []))) or None,
            work_location=workplace,
        )
