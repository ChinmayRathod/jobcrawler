"""Rippling's public Algolia search and structured ATS job pages.

The browser's public search-only key is discovered for each instance and kept in
memory. No account cookies, private API credentials or copied keys are required.
"""

import re
from copy import deepcopy
from urllib.parse import urljoin
from uuid import UUID

from ..text import html_to_text
from .base import CrawlerError
from .common import HttpCrawler, identity, make_job, obj, text
from .parameters import integer
from .public_feeds import embedded_json, public_url, strings

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer", "location": "india", "include_remote": True,
    "max_jobs": 25, "max_pages": 100, "timeout": 30, "request_delay": 0.25,
    "search_params": {"hitsPerPage": 20, "page": 0, "facetFilters": []},
    "detail_params": {},
}


class RipplingCrawler(HttpCrawler):
    company = "rippling"
    DEFAULT_PARAMETERS = PARAMETERS
    PAGE = "https://www.rippling.com/careers/open-roles"
    JOB_BASE = "https://ats.rippling.com/rippling/jobs/"

    def _bootstrap(self):
        if hasattr(self, "_search_url"):
            return
        page = self._html(self.PAGE)
        data = obj(embedded_json(page, script_id="__NEXT_DATA__")[0])
        props = obj(obj(data.get("props")).get("pageProps"))
        index = text(obj(props.get("data")).get("algoliaIndexName"))
        if not index or not re.fullmatch(r"careers_[A-Za-z0-9_-]+", index):
            raise CrawlerError("Rippling changed its public careers search index")
        script = re.search(r'<script\b[^>]*src="([^"<>]*/_next/static/chunks/pages/_app-[A-Za-z0-9]+\.js)"', page)
        if not script:
            raise CrawlerError("Rippling public search bootstrap script is unavailable")
        script_url = public_url(urljoin(self.PAGE, script.group(1)), {"www.rippling.com"})
        code = self._html(script_url)
        config = re.search(r'let\s+\w+="([A-Z0-9]{10})";\w+\.env\.ALGOLIA_ADMIN_API_KEY;let\s+\w+="([a-f0-9]{32})"', code)
        if not config:
            raise CrawlerError("Rippling changed its public search configuration; refresh the bootstrap parser")
        app_id, public_search_key = config.groups()
        self._search_url = f"https://{app_id.lower()}-dsn.algolia.net/1/indexes/{index}/query"
        self._search_headers = {"X-Algolia-Application-Id": app_id, "X-Algolia-API-Key": public_search_key}

    def search(self, request=None):
        request = self._request(request)
        self._bootstrap()
        body = deepcopy(self.parameters["search_params"])
        start = integer(body.pop("page", 0), "page")
        size = integer(body.get("hitsPerPage"), "hitsPerPage", minimum=1)
        body["query"] = request.query
        if request.location.strip():
            data = self._json("POST", self._search_url, headers=self._search_headers,
                              json={**body, "page": 0, "hitsPerPage": 1, "facets": ["locationNames"]})
            if type(data.get("nbHits")) is not int or data["nbHits"] < 0:
                raise CrawlerError("Rippling returned an invalid result count")
            if data.get("nbHits") == 0:
                return
            locations = obj(obj(data.get("facets"), "facets").get("locationNames"), "locationNames")
            selected = ["locationNames:" + name for name in locations if request.location.casefold() in name.casefold()]
            if not selected:
                return
            filters = body.get("facetFilters", [])
            if not isinstance(filters, list):
                raise ValueError("Rippling facetFilters must be a list")
            body["facetFilters"] = [*filters, selected]

        def page(number):
            data = self._json("POST", self._search_url, headers=self._search_headers, json={**body, "page": number})
            if data.get("page") != number or data.get("hitsPerPage") != size:
                raise CrawlerError("Rippling returned unexpected pagination metadata")
            return data.get("hits"), data.get("nbHits")

        # objectID identifies a job/location combination; jobId identifies the actual posting.
        yield from self._paginate(request, page, lambda d: d.get("jobId"), start=start, page_size=size)

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        try:
            if str(UUID(job_id)) != job_id:
                raise ValueError
        except ValueError as exc:
            raise ValueError("Rippling job IDs must be UUID strings") from exc
        page = self._html(self.JOB_BASE + job_id, params=self.parameters["detail_params"])
        data = obj(embedded_json(page, script_id="__NEXT_DATA__")[0])
        api = obj(obj(obj(data.get("props")).get("pageProps")).get("apiData"), "apiData")
        d = obj(api.get("jobPost"), "jobPost")
        if identity(d.get("uuid")) != job_id or d.get("unlistedFromSearch") is True:
            raise CrawlerError("Rippling returned an unavailable or mismatched public job")
        description = obj(d.get("description"), "description")
        return make_job(company=self.company, job_id=job_id,
                        title=text(d.get("name")), description=html_to_text("\n".join(text(description.get(k)) or "" for k in ("company", "role"))),
                        job_url=public_url(d.get("url"), {"ats.rippling.com", "ats.us1.rippling.com"}),
                        locations=strings(d.get("workLocations")),
                        department=text(obj(d.get("department") or {}).get("name")),
                        employment_type=text(obj(d.get("employmentType") or {}).get("id")))
