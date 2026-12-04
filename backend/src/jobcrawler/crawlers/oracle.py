"""Oracle jobs. Edit PARAMETERS below to change your default experiment."""

from .oracle_recruiting import OracleRecruitingCrawler

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer II",
    "location": "india",
    "include_remote": True,
    "max_jobs": 25,
    "max_pages": 100,
    "timeout": 30,
    "request_delay": 0.25,
    "search_params": {"limit": 25, "offset": 0, "sortBy": "POSTING_DATES_DESC"},
    "detail_params": {},
}


class OracleCrawler(OracleRecruitingCrawler):
    company = "oracle"
    DEFAULT_PARAMETERS = PARAMETERS
    SITE_NUMBER = "CX_45001"
    BASE_URL = "https://eeho.fa.us2.oraclecloud.com/hcmRestApi/resources/latest"
    PUBLIC_JOB_BASE = "https://careers.oracle.com/en/sites/jobsearch/job/"
    # This tenant can overstate TotalJobsCount even after the final offset is empty.
    # Preserve the discrepancy as a warning after fetching the available listings.
    ALLOW_COUNT_MISMATCH = True
