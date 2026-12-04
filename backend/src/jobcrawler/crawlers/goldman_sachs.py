"""Goldman Sachs public GraphQL search and details."""

from copy import deepcopy
from urllib.parse import quote, urlsplit

from ..text import html_to_text
from .base import CrawlerError
from .common import HttpCrawler, identity, make_job, obj, place, text, timestamp, unique, rows
from .oracle_recruiting import finder, requisition_description
from .parameters import integer

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer II",
    "location": "india",
    "include_remote": True,
    "max_jobs": 25,
    "max_pages": 100,
    "timeout": 30,
    "request_delay": 0.25,
    "search_params": {
        "page": {"pageSize": 20, "pageNumber": 0},
        "sort": {"sortStrategy": "POSTED_DATE", "sortOrder": "DESC"},
        "experiences": ["EARLY_CAREER", "PROFESSIONAL"],
        "filters": [],
    },
    "detail_params": {"externalSourceFetch": True},
}

SEARCH_QUERY = """
query GetRoles($searchQueryInput: RoleSearchQueryInput!) {
  roleSearch(searchQueryInput: $searchQueryInput) {
    totalCount
    items { roleId externalSource { sourceId } }
  }
}
"""
DETAIL_QUERY = """
query GetRoleById($externalSourceId: String!, $externalSourceFetch: Boolean) {
  role(externalSourceId: $externalSourceId, externalSourceFetch: $externalSourceFetch) {
    roleId jobTitle jobFunction division descriptionHtml status applyActive
    locations { primary state country city }
    jobType { code description }
    externalSource { sourceId externalApplicationUrl }
  }
}
"""


class GoldmanSachsCrawler(HttpCrawler):
    company = "goldman_sachs"
    DEFAULT_PARAMETERS = PARAMETERS
    URL = "https://api-higher.gs.com/gateway/api/v1/graphql"
    ORACLE_HOST = "hdpc.fa.us2.oraclecloud.com"
    ORACLE_SITE = "LateralHiring"

    def search(self, request=None):
        request = self._request(request)
        params = deepcopy(self.parameters["search_params"])
        pagination = obj(params.get("page"), "search_params.page")
        start = integer(pagination.get("pageNumber", 0), "pageNumber")
        size = integer(pagination.get("pageSize"), "pageSize", minimum=1)
        filters = rows(params.get("filters"), "filters")
        if request.location.strip():
            # The shared location input takes precedence over native LOCATION filters.
            filters = [x for x in filters if x.get("filterCategoryType") != "LOCATION"]
            filters.append({"filterCategoryType": "LOCATION", "filters": [
                {"filter": request.location.strip().title(), "subFilters": []}
            ]})
        params.update(filters=filters, searchTerm=request.query)

        def page(number):
            data = self._json("POST", self.URL, json={
                "operationName": "GetRoles", "query": SEARCH_QUERY,
                "variables": {"searchQueryInput": {**params, "page": {"pageSize": size, "pageNumber": number}}},
            })
            result = obj(obj(data.get("data"), "data").get("roleSearch"), "roleSearch")
            return result.get("items"), result.get("totalCount")

        yield from self._paginate(request, page, lambda x: obj(x.get("externalSource"), "externalSource").get("sourceId"),
                                  start=start, page_size=size)

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        payload = self._json("POST", self.URL, json={
            "operationName": "GetRoleById", "query": DETAIL_QUERY,
            "variables": {**self.parameters["detail_params"], "externalSourceId": job_id},
        })
        d = obj(obj(payload.get("data"), "data").get("role"), "role")
        source = obj(d.get("externalSource"), "externalSource")
        if identity(source.get("sourceId")) != job_id:
            raise CrawlerError("Goldman Sachs returned details for a different job")
        if d.get("applyActive") is False or d.get("status") not in (None, "POSTED"):
            raise CrawlerError(f"Goldman Sachs job {job_id} is not open for applications")
        job_type = obj(d.get("jobType") or {}, "jobType")
        locations = d.get("locations")
        description = html_to_text(text(d.get("descriptionHtml")) or "")
        posted_at = None
        if not description:
            details = self._linked_requisition(job_id, source.get("externalApplicationUrl"))
            description = requisition_description(details)
            posted_at = timestamp(details.get("ExternalPostedStartDate"))
        if not description:
            raise CrawlerError(f"Goldman Sachs job {job_id} has no published description")
        return make_job(
            company=self.company, job_id=job_id, requisition_id=job_id, title=text(d.get("jobTitle")),
            description=description, posted_at=posted_at,
            job_url="https://higher.gs.com/roles/" + quote(job_id, safe=""),
            locations=unique(place(x) for x in rows([] if locations is None else locations, "locations")),
            department=text(d.get("division")), profession=text(d.get("jobFunction")),
            employment_type=text(job_type.get("description")),
        )

    def _linked_requisition(self, job_id, application_url):
        """Recover a missing description only from the verified Goldman ATS tenant."""
        try:
            url = urlsplit(text(application_url) or "")
        except ValueError as exc:
            raise CrawlerError(f"Goldman Sachs job {job_id} has an invalid source link") from exc
        path = f"/hcmUI/CandidateExperience/en/sites/{self.ORACLE_SITE}/job/{quote(job_id, safe='')}"
        if (url.scheme != "https" or url.netloc != self.ORACLE_HOST
                or url.path not in (path, path + "/apply", path + "/apply/email")):
            raise CrawlerError(f"Goldman Sachs job {job_id} has no published description or supported source link")
        payload = self._json(
            "GET", f"https://{self.ORACLE_HOST}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails",
            params={"onlyData": "true", "expand": "all",
                    "finder": finder("ById", {"Id": job_id, "siteNumber": self.ORACLE_SITE})},
        )
        details = rows(payload.get("items"), "linked job details")
        if len(details) != 1 or identity(details[0].get("Id")) != job_id:
            raise CrawlerError(f"Goldman Sachs linked job {job_id} is unavailable or has a mismatched ID")
        return details[0]
