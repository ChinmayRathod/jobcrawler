"""JPMorgan jobs. Edit PARAMETERS below to change your default experiment."""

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


class JPMorganCrawler(OracleRecruitingCrawler):
    company = "jpmorgan"
    DEFAULT_PARAMETERS = PARAMETERS
    SITE_NUMBER = "CX_1001"
    BASE_URL = "https://jpmc.fa.oraclecloud.com/hcmRestApi/resources/latest"
    PUBLIC_JOB_BASE = "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/"
