"""Editable walmart defaults for the public Workday careers feed."""

from .workday import WorkdayCrawler

PARAMETERS = {
    "since_date": None,
    "query": "Engineer", "location": "india", "include_remote": True,
    "max_jobs": 25, "max_pages": 100, "timeout": 30, "request_delay": 0.25,
    "search_params": {"limit": 20, "offset": 0, "appliedFacets": {}},
    "detail_params": {},
}


class WalmartWorkdayCrawler(WorkdayCrawler):
    company = "walmart_workday"
    DEFAULT_PARAMETERS = PARAMETERS
    HOST = "walmart.wd504.myworkdayjobs.com"
    TENANT = "walmart"
    SITE = "WalmartExternal"

