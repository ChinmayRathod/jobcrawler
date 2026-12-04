"""Public Oracle Recruiting protocol shared by Oracle, JPMorgan and Amex."""

from urllib.parse import quote

from ..text import html_to_text
from .base import CrawlerError
from .common import HttpCrawler, identity, make_job, rows, text, timestamp, unique
from .parameters import integer


def finder(name, values):
    parts = []
    for key, value in values.items():
        if value is None:
            continue
        value = str(value).lower() if isinstance(value, bool) else str(value)
        # Oracle finder expressions have their own delimiters, beyond URL encoding.
        if any(c in str(key) + value for c in ',;"'):
            raise ValueError("Oracle finder values cannot contain commas, semicolons or quotes; "
                             "use a locationId for compound location names")
        parts.append(f"{key}={value}")
    return name + ";" + ",".join(parts)


def requisition_description(details):
    parts = [text(details.get(key)) for key in
             ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")]
    return html_to_text("\n".join(part for part in parts if part))


class OracleRecruitingCrawler(HttpCrawler):
    BASE_URL = ""
    SITE_NUMBER = ""
    PUBLIC_JOB_BASE = ""
    ALLOW_COUNT_MISMATCH = False

    def search(self, request=None):
        request = self._request(request)
        params = self.parameters["search_params"].copy()
        start = integer(params.pop("offset", 0), "search_params.offset")
        integer(params.get("limit"), "search_params.limit", minimum=1)
        params.update(siteNumber=self.SITE_NUMBER, keyword=request.query, location=request.location)

        def page(offset):
            data = self._json("GET", self.BASE_URL + "/recruitingCEJobRequisitions", params={
                "onlyData": "true", "expand": "requisitionList",
                "finder": finder("findReqs", {**params, "offset": offset}),
            })
            containers = rows(data.get("items"), "search items")
            if len(containers) != 1:
                raise CrawlerError(f"{self.company} search is missing its result container")
            return containers[0].get("requisitionList"), containers[0].get("TotalJobsCount")

        yield from self._paginate(request, page, lambda x: x.get("Id"), start=start,
                                  allow_count_mismatch=self.ALLOW_COUNT_MISMATCH)

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        payload = self._json("GET", self.BASE_URL + "/recruitingCEJobRequisitionDetails", params={
            **self.parameters["detail_params"], "onlyData": "true", "expand": "all",
            "finder": finder("ById", {"Id": job_id, "siteNumber": self.SITE_NUMBER}),
        })
        details = rows(payload.get("items"), "job details")
        if len(details) != 1 or identity(details[0].get("Id")) != job_id:
            raise CrawlerError(f"{self.company} job {job_id} is unavailable or has a mismatched ID")
        d = details[0]
        locations = [text(d.get("PrimaryLocation"))]
        secondary = d.get("secondaryLocations")
        locations.extend(text(x.get("Name")) for x in rows([] if secondary is None else secondary, "secondaryLocations"))
        workplace = text(d.get("WorkplaceType"))
        return make_job(
            company=self.company, job_id=job_id, requisition_id=job_id,
            title=text(d.get("Title")), description=requisition_description(d),
            job_url=self.PUBLIC_JOB_BASE + quote(job_id, safe=""),
            posted_at=timestamp(d.get("ExternalPostedStartDate")), locations=unique(locations),
            department=text(d.get("Department")), employment_type=text(d.get("JobSchedule")),
            work_location=workplace.lower() if workplace else None, profession=text(d.get("JobFunction")),
        )
