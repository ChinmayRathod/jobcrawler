"""Adapter for Microsoft's public careers search and position endpoints."""

import logging
import math
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..models import Job, SearchRequest
from ..text import html_to_text
from .base import CrawlBudgetReached, CrawlerError, JobCrawler, RateLimitError, RetryableCrawlerError
from .parameters import integer, merge_parameters, validate_request

logger = logging.getLogger(__name__)

# Edit these defaults, or pass parameters={...} when constructing the crawler.
PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer II",
    "location": "india",
    "include_remote": True,
    "max_jobs": 25,
    "max_pages": 100,
    "timeout": 30,
    "request_delay": 0.25,
    # Microsoft controls its page size. start is a result offset.
    "search_params": {"start": 0, "sort_by": "timestamp", "hl": "en"},
    "detail_params": {"hl": "en"},
}


def _text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        parts = [_text(item) for item in value]
        return "; ".join(part for part in parts if part) or None
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return str(value).strip() or None
    raise CrawlerError("Microsoft returned an unexpected text field type")


def _position_id(value) -> str:
    result = _text(value)
    if not result or isinstance(value, list):
        raise CrawlerError("Microsoft returned a position without a valid id")
    return result


def _posted_at(value) -> str | None:
    if value is None:
        return None
    try:
        if isinstance(value, bool):
            raise ValueError
        return datetime.fromtimestamp(float(value), timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise CrawlerError("Microsoft returned an invalid postedTs timestamp") from exc


class MicrosoftCrawler(JobCrawler):
    company = "microsoft"
    supports_remote_filter = True
    BASE_URL = "https://apply.careers.microsoft.com"
    DEFAULT_PARAMETERS = PARAMETERS

    def __init__(
        self,
        *,
        parameters: dict | None = None,
        include_insights: bool = False,
        timeout: float | None = None,
        request_delay: float | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.parameters = merge_parameters(self.DEFAULT_PARAMETERS, parameters)
        self.search_request()
        integer(self.parameters["max_pages"], "max_pages", minimum=1)
        timeout = self.parameters["timeout"] if timeout is None else timeout
        request_delay = self.parameters["request_delay"] if request_delay is None else request_delay
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or timeout <= 0
                or isinstance(request_delay, bool) or not isinstance(request_delay, (int, float))
                or not math.isfinite(request_delay) or request_delay < 0):
            raise ValueError("timeout must be finite and positive; request_delay must be finite and nonnegative")
        self.include_insights = include_insights
        self.timeout = timeout
        self.request_delay = request_delay
        self._requested = False
        self._owns_session = session is None
        self.session = session if session is not None else requests.Session()
        if self._owns_session:
            retry = Retry(
                total=3,
                backoff_factor=0.5,
                status_forcelist=(429, 500, 502, 503, 504),
                allowed_methods=frozenset({"GET"}),
                respect_retry_after_header=True,
                raise_on_status=False,
            )
            self.session.mount("https://", HTTPAdapter(max_retries=retry))
            self.session.headers.update({"Accept": "application/json", "User-Agent": "jobcrawler/0.1"})

    def close(self) -> None:
        if self._owns_session:
            self.session.close()

    def _get(self, endpoint: str, **params) -> dict:
        if self._requested and self.request_delay:
            time.sleep(self.request_delay)
        self._requested = True
        try:
            response = self.session.get(
                f"{self.BASE_URL}/api/pcsx/{endpoint}",
                params={"domain": "microsoft.com", **params},
                timeout=self.timeout,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status == 429:
                retry_after = 60
                header = exc.response.headers.get("Retry-After")
                if isinstance(header, str):
                    try:
                        retry_after = max(1, int(header))
                    except ValueError:
                        try:
                            retry_after = max(1, math.ceil((parsedate_to_datetime(header) - datetime.now(timezone.utc)).total_seconds()))
                        except (TypeError, ValueError, OverflowError):
                            pass
                raise RateLimitError(
                    "Microsoft is temporarily rate limiting requests (HTTP 429). "
                    "Please wait before checking again. Your saved jobs are still available.", retry_after,
                ) from exc
            if status == 403:
                raise CrawlerError(
                    f"Microsoft {endpoint} request failed (HTTP 403). Microsoft refused this request; try again later."
                ) from exc
            reason = f"HTTP {status}" if status else type(exc).__name__
            raise CrawlerError(f"Microsoft {endpoint} request failed ({reason})") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise CrawlerError(f"Microsoft {endpoint} returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise CrawlerError(f"Microsoft {endpoint} returned an invalid response object")
        if payload.get("status", 200) != 200:
            raise CrawlerError(f"Microsoft {endpoint} reported an API error")
        error = payload.get("error")
        if error and (not isinstance(error, dict) or error.get("message") or error.get("body")):
            raise CrawlerError(f"Microsoft {endpoint} reported an API error")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise CrawlerError(f"Microsoft {endpoint} response is missing data")
        return data

    def search(self, request: SearchRequest | None = None) -> Iterator[str]:
        request = self.search_request() if request is None else request
        validate_request(request)
        params = self.parameters["search_params"].copy()
        start = integer(params.pop("start", 0), "search_params.start")
        params.update(query=request.query, location=request.location,
                      filter_include_remote=int(request.include_remote))
        seen: set[str] = set()
        for _ in range(self.parameters["max_pages"]):
            data = self._get("search", **{**params, "start": start})
            positions = data.get("positions")
            if not isinstance(positions, list):
                raise CrawlerError("Microsoft search response is missing positions")
            count = data.get("count")
            if count is not None and (type(count) is not int or count < 0):
                raise CrawlerError("Microsoft search returned an invalid count")
            if not positions:
                if count is not None and start < count:
                    raise CrawlerError("Microsoft pagination ended before the reported count")
                return
            previous_count = len(seen)
            for position in positions:
                if not isinstance(position, dict):
                    raise CrawlerError("Microsoft search returned an invalid position")
                job_id = _position_id(position.get("id"))
                if job_id in seen:
                    continue
                seen.add(job_id)
                yield job_id
                if len(seen) >= request.max_jobs:
                    return
            if len(seen) == previous_count:
                raise CrawlerError("Microsoft pagination made no progress (repeated positions)")
            start += len(positions)
            if count is not None and start >= count:
                return
        raise CrawlerError("Microsoft reached max_pages before completing the requested search")

    def fetch_job(self, job_id: str, *, location: str = "") -> Job:
        data = self._get("position_details", **{
            **self.parameters["detail_params"], "position_id": job_id, "queried_location": location,
        })
        if _position_id(data.get("id")) != job_id:
            raise CrawlerError("Microsoft returned details for a different position")
        title = _text(data.get("name"))
        description = _text(data.get("jobDescription"))
        if not title or not description:
            raise CrawlerError(f"Microsoft position {job_id} is missing its title or description")
        locations = data.get("locations")
        if locations is None:
            location_value = _text(data.get("location"))
            locations = [location_value] if location_value else []
        if not isinstance(locations, list) or any(not isinstance(item, str) for item in locations):
            raise CrawlerError("Microsoft returned invalid locations")
        source_url = _text(data.get("publicUrl")) or _text(data.get("positionUrl"))
        job_url = urljoin(self.BASE_URL, source_url or f"/careers/job/{quote(job_id, safe='')}")
        if urlparse(job_url).scheme not in {"http", "https"} or not urlparse(job_url).netloc:
            raise CrawlerError("Microsoft returned an invalid job URL")
        skills = titles = None
        if self.include_insights:
            try:
                insight_data = self._get("position_insights", position_id=job_id)
                insights = insight_data.get("insights")
                if not isinstance(insights, dict):
                    raise CrawlerError("Microsoft returned invalid insights")
                skills = self._insight_names(insights.get("skills"))
                titles = self._insight_names(insights.get("titles"))
            except (CrawlBudgetReached, RetryableCrawlerError):
                raise
            except CrawlerError as exc:
                # Supplemental insights must not discard an otherwise valid job.
                skills = titles = None
                logger.warning("crawl.insights_unavailable company=%s error_type=%s", self.company, type(exc).__name__)
        try:
            return Job(
                company=self.company, job_id=job_id, title=title,
                description=html_to_text(description), job_url=job_url,
                requisition_id=_text(data.get("displayJobId")) or _text(data.get("atsJobId")),
                posted_at=_posted_at(data.get("postedTs")), locations=locations,
                department=_text(data.get("department")),
                work_site=_text(data.get("efcustomTextWorkSite")),
                work_location=_text(data.get("workLocationOption")),
                employment_type=_text(data.get("efcustomTextEmploymentType")),
                role_type=_text(data.get("efcustomTextRoletype")),
                profession=_text(data.get("efcustomTextCurrentProfession")),
                discipline=_text(data.get("efcustomTextTaDisciplineName")),
                travel=_text(data.get("efcustomTextRequiredTravel")),
                insight_skills=skills, insight_titles=titles,
            )
        except ValueError as exc:
            raise CrawlerError(f"Microsoft position {job_id} is invalid: {exc}") from exc

    @staticmethod
    def _insight_names(value) -> list[str] | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise CrawlerError("Microsoft returned invalid insight entries")
        return list(value)
