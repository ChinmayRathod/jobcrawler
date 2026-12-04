"""Uber's current careers site uses Oracle Recruiting."""

from .oracle_recruiting import OracleRecruitingCrawler

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer", "location": "india", "include_remote": True,
    "max_jobs": 25, "max_pages": 100, "timeout": 30, "request_delay": 0.25,
    "search_params": {"limit": 25, "offset": 0, "sortBy": "POSTING_DATES_DESC"},
    "detail_params": {},
}


class UberCrawler(OracleRecruitingCrawler):
    company = "uber"
    DEFAULT_PARAMETERS = PARAMETERS
    BASE_URL = "https://iaziqy.fa.ocs.oraclecloud.com/hcmRestApi/resources/latest"
    SITE_NUMBER = "UberCareers"
    PUBLIC_JOB_BASE = "https://iaziqy.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/UberCareers/job/"

