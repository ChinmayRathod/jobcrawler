"""Shared HTTP and validation helpers; provider protocols stay in their adapters."""

import math
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..models import Job
from ..dates import calendar_date
from .base import CrawlerError, JobCrawler, RateLimitError, RetryableCrawlerError
from .parameters import integer, merge_parameters, validate_request


def obj(value, name="response") -> dict:
    if not isinstance(value, dict):
        raise CrawlerError(f"Expected an object for {name}")
    return value


def rows(value, name="jobs") -> list[dict]:
    if not isinstance(value, list) or any(not isinstance(x, dict) for x in value):
        raise CrawlerError(f"Expected a list of objects for {name}")
    return value


def text(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CrawlerError("Expected a text field")
    return value.strip() or None


def identity(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).strip():
        raise CrawlerError("Missing or invalid job ID")
    return str(value).strip()


def timestamp(value) -> str | None:
    value = text(value)
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timestamp has no timezone")
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")
    except ValueError as exc:
        raise CrawlerError("Invalid posting timestamp (expected a timezone)") from exc


def source_calendar_date(value, format=None):
    """Keep an employer calendar date without inventing a timezone."""
    value = text(value)
    if value is None:
        return None
    try:
        return (datetime.strptime(value, format).date() if format else calendar_date(value)).isoformat()
    except ValueError as exc:
        raise CrawlerError("Invalid employer calendar date") from exc


def unique(values) -> list[str]:
    return list(dict.fromkeys(x for x in values if x))


def place(value: dict) -> str:
    return ", ".join(x for x in (text(value.get("city")),
                                 text(value.get("state")) or text(value.get("stateCode")),
                                 text(value.get("country"))) if x)


def make_job(**values) -> Job:
    try:
        return Job(**values)
    except (ValueError, TypeError) as exc:
        raise CrawlerError(f"Invalid job details: {exc}") from exc


class HttpCrawler(JobCrawler):
    DEFAULT_PARAMETERS: dict = {}

    def __init__(self, *, parameters=None, include_insights=False, timeout=None,
                 request_delay=None, session=None):
        self.parameters = merge_parameters(self.DEFAULT_PARAMETERS, parameters)
        self.search_request()  # Validate before opening a session or making a request.
        integer(self.parameters["max_pages"], "max_pages", minimum=1)
        if include_insights:
            raise ValueError(f"{self.company} does not support supplemental insights")
        self.timeout = self.parameters["timeout"] if timeout is None else timeout
        self.request_delay = self.parameters["request_delay"] if request_delay is None else request_delay
        if (isinstance(self.timeout, bool) or not isinstance(self.timeout, (int, float))
                or not math.isfinite(self.timeout) or self.timeout <= 0
                or isinstance(self.request_delay, bool) or not isinstance(self.request_delay, (int, float))
                or not math.isfinite(self.request_delay) or self.request_delay < 0):
            raise ValueError("timeout must be positive; request_delay must be nonnegative and finite")
        self._owns_session = session is None
        self.session = requests.Session() if session is None else session
        self._requested = False
        self.warnings = []
        if self._owns_session:
            # Every POST made by these adapters is a read-only search/detail operation.
            retry = Retry(total=3, backoff_factor=0.5, status_forcelist=(429, 500, 502, 503, 504),
                          allowed_methods=frozenset({"GET", "POST"}),
                          respect_retry_after_header=True, raise_on_status=False)
            self.session.mount("https://", HTTPAdapter(max_retries=retry))
            self.session.headers.update({"Accept": "application/json", "User-Agent": "jobcrawler/0.1"})

    def close(self):
        if self._owns_session:
            self.session.close()

    def _response(self, method, url, **kwargs):
        if self._requested and self.request_delay:
            time.sleep(self.request_delay)
        self._requested = True
        try:
            response = self.session.request(method, url, timeout=self.timeout, **kwargs)
            response.raise_for_status()
        except requests.RequestException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (429, 503):
                delay = 60
                header = exc.response.headers.get("Retry-After")
                if isinstance(header, str):
                    try:
                        delay = max(1, int(header))
                    except ValueError:
                        try:
                            delay = max(1, math.ceil((parsedate_to_datetime(header)
                                                    - datetime.now(timezone.utc)).total_seconds()))
                        except (ValueError, TypeError, OverflowError):
                            pass
                if status == 429:
                    raise RateLimitError(f"{self.company} is rate limiting requests (HTTP 429)", delay) from exc
                raise RetryableCrawlerError(
                    f"{self.company} is temporarily unavailable (HTTP 503). "
                    "Try again after the cooldown; saved jobs are safe.", delay,
                ) from exc
            reason = f"HTTP {status}" if status else type(exc).__name__
            raise CrawlerError(f"{self.company} request failed ({reason})") from exc
        return response

    def _json_value(self, method, url, **kwargs):
        response = self._response(method, url, **kwargs)
        try:
            data = response.json()
        except ValueError as exc:
            raise CrawlerError(f"{self.company} returned invalid JSON") from exc
        if isinstance(data, dict) and (data.get("errors") or data.get("error")):
            errors = data.get("errors")
            statuses = []
            if isinstance(errors, list):
                for error in errors:
                    if isinstance(error, dict):
                        extensions = error.get("extensions")
                        status = error.get("statusCode")
                        if status is None and isinstance(extensions, dict):
                            status = extensions.get("statusCode")
                        if type(status) is int:
                            statuses.append(status)
            if 429 in statuses:
                target = getattr(response, "url", None) or url
                adapter = self.session.get_adapter(target) if self._owns_session else None
                delay = adapter.pacer.cooldown(adapter.pacer.group(target), None) if hasattr(adapter, "pacer") else 60
                raise RateLimitError(f"{self.company} API is rate limiting requests (429)", delay)
            reason = " (job unavailable, 404)" if 404 in statuses else ""
            raise CrawlerError(f"{self.company} reported an API error{reason}")
        return data

    def _json(self, method, url, **kwargs):
        return obj(self._json_value(method, url, **kwargs))

    def _html(self, url, **kwargs):
        return self._response("GET", url, **kwargs).text

    def _request(self, request):
        self.warnings.clear()
        self.scan_progress = None
        self.scan_limit_reached = False
        request = self.search_request() if request is None else request
        validate_request(request)
        if not request.include_remote:
            raise CrawlerError(f"{self.company} does not yet support include_remote=False; "
                               "use verified native search_params filters instead")
        return request

    def _paginate(self, request, fetch_page, get_id, *, start=0, page_size=None,
                  allow_count_mismatch=False):
        """Offset pagination when page_size is None, otherwise zero-based page numbers."""
        integer(start, "starting page/offset")
        if page_size is not None:
            integer(page_size, "page size", minimum=1)
        consumed = start if page_size is None else start * page_size
        cursor, seen = start, set()
        for _ in range(self.parameters["max_pages"]):
            records, total = fetch_page(cursor)
            records = rows(records)
            if total is not None and (type(total) is not int or total < 0):
                raise CrawlerError(f"{self.company} returned an invalid result count")
            if not records:
                if total is not None and consumed < total:
                    if allow_count_mismatch and seen:
                        self.warnings.append(
                            f"The API reported {total} results but ended after {consumed} positions. "
                            f"Fetched {len(seen)} unique listings; source coverage may be incomplete."
                        )
                        return
                    raise CrawlerError(f"{self.company} pagination ended before its reported count")
                return
            previous_count = len(seen)
            for record in records:
                job_id = identity(get_id(record))
                if job_id in seen:
                    continue
                seen.add(job_id)
                yield job_id
                if len(seen) >= request.max_jobs:
                    return
            if len(seen) == previous_count:
                raise CrawlerError(f"{self.company} pagination made no progress (repeated jobs)")
            consumed += len(records)
            cursor += len(records) if page_size is None else 1
            if total is not None and consumed >= total:
                return
        raise CrawlerError(f"{self.company} reached max_pages before completing the requested search")
