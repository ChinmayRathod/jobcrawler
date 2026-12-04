"""Editable Morgan Stanley defaults for the public Workday careers feed."""

from .workday import WorkdayCrawler

PARAMETERS = {
    "since_date": None,
    "query": "Associate", "location": "india",
    "max_jobs": 25, "max_pages": 100, "timeout": 30, "request_delay": 0.25,
    "search_params": {"limit": 20, "offset": 0, "appliedFacets": {}},
    "detail_params": {},
}


class MorganStanleyCrawler(WorkdayCrawler):
    company = "morgan_stanley"
    DEFAULT_PARAMETERS = PARAMETERS
    HOST = "ms.wd5.myworkdayjobs.com"
    TENANT = "ms"
    SITE = "External"

