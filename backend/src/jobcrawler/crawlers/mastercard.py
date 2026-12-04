"""Editable mastercard defaults for the public Workday careers feed."""

from .workday import WorkdayCrawler

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer", "location": "india", "include_remote": True,
    "max_jobs": 25, "max_pages": 100, "timeout": 30, "request_delay": 0.25,
    "search_params": {"limit": 20, "offset": 0, "appliedFacets": {}},
    "detail_params": {},
}


class MastercardCrawler(WorkdayCrawler):
    company = "mastercard"
    DEFAULT_PARAMETERS = PARAMETERS
    HOST = "mastercard.wd1.myworkdayjobs.com"
    TENANT = "mastercard"
    SITE = "CorporateCareers"

