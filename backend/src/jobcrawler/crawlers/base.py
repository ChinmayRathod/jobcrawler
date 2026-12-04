from abc import ABC, abstractmethod
from collections.abc import Iterator

from ..models import Job, SearchRequest


class CrawlerError(Exception):
    """An upstream request failed or the provider response changed."""


class CrawlBudgetReached(CrawlerError):
    """A crawl ended at an application budget or shutdown boundary."""


class RetryableCrawlerError(CrawlerError):
    """Stop this provider's check and wait before another attempt."""

    def __init__(self, message: str, retry_after: int = 60) -> None:
        super().__init__(message)
        self.retry_after = max(1, retry_after)


class RateLimitError(RetryableCrawlerError):
    """The provider asked us to stop sending requests for now."""


class JobCrawler(ABC):
    """Providers handle HTTP and mapping; persistence belongs to the repository."""

    supports_remote_filter = False
    # Optional, provider-owned JSON state. CheckRunner persists it between matching searches.
    supports_search_state = False
    search_state: dict | None = None
    scan_progress: dict | None = None
    scan_limit_reached = False
    warnings: list[str] | tuple[str, ...] = ()

    @property
    @abstractmethod
    def company(self) -> str:
        """Stable lowercase company identifier, e.g. 'microsoft'."""

    @abstractmethod
    def search(self, request: SearchRequest) -> Iterator[str]:
        """Yield unique source IDs, paginating up to request.max_jobs."""

    @abstractmethod
    def fetch_job(self, job_id: str, *, location: str = "") -> Job:
        """Fetch and normalize one complete job, or raise CrawlerError."""

    def search_request(self, **overrides) -> SearchRequest:
        """Build a request from this crawler's editable defaults and explicit overrides."""
        from .parameters import search_request

        return search_request(getattr(self, "parameters", {}), **overrides)

    def close(self) -> None:
        """Release provider resources, if any."""

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()
