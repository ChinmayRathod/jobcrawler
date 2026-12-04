"""Editable ebay defaults for the public Workday careers feed."""

from .workday import WorkdayCrawler

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer", "location": "india", "include_remote": True,
    "max_jobs": 25, "max_pages": 100, "timeout": 30, "request_delay": 0.25,
    "search_params": {"limit": 20, "offset": 0, "appliedFacets": {}},
    "detail_params": {},
}


class EbayCrawler(WorkdayCrawler):
    company = "ebay"
    DEFAULT_PARAMETERS = PARAMETERS
    HOST = "ebay.wd5.myworkdayjobs.com"
    TENANT = "ebay"
    SITE = "apply"

