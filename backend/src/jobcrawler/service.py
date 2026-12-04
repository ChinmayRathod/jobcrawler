"""Company-neutral orchestration with explicit partial-failure reporting."""

from dataclasses import asdict, dataclass, field
from collections.abc import Callable

from .crawlers.base import CrawlBudgetReached, CrawlerError, JobCrawler, RetryableCrawlerError
from .models import SavedJob, SearchRequest
from .repository import JobRepository
from .dates import classify, now_utc



@dataclass(frozen=True)
class CrawlFailure:
    stage: str
    job_id: str | None
    message: str


@dataclass
class CrawlResult:
    company: str
    jobs: list[SavedJob] = field(default_factory=list)
    errors: list[CrawlFailure] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    attempted_count: int = 0
    retry_after: int | None = None
    saved_jobs: list[SavedJob] = field(default_factory=list)
    undated_jobs: list[SavedJob] = field(default_factory=list)
    older_count: int = 0
    future_count: int = 0
    scan_limit_reached: bool = False
    scan_progress: dict | None = None

    @property
    def status(self) -> str:
        if not self.errors:
            return "complete"
        return "partial" if self.saved_jobs else "failed"

    def to_dict(self) -> dict:
        return {
            "schema_version": "1.1",
            "company": self.company,
            "status": self.status,
            "jobs": [job.to_dict() for job in self.jobs],
            "errors": [asdict(error) for error in self.errors],
            "warnings": list(self.warnings),
            "undated_jobs": [job.to_dict() for job in self.undated_jobs],
            "counts": self.counts,
            "scan_limit_reached": self.scan_limit_reached,
            "scan_progress": self.scan_progress,
        }

    @property
    def counts(self) -> dict:
        return {"checked": self.attempted_count, "saved": len(self.saved_jobs),
                "matched": len(self.jobs), "undated": len(self.undated_jobs),
                "older": self.older_count, "future": self.future_count}


def crawl(
    crawler: JobCrawler, repository: JobRepository, request: SearchRequest,
    *, on_progress: Callable[[CrawlResult], None] | None = None,
) -> CrawlResult:
    result = CrawlResult(company=crawler.company)
    comparison_time = now_utc()
    seen: set[str] = set()
    try:
        for job_id in crawler.search(request):
            if job_id in seen:
                continue
            seen.add(job_id)
            result.attempted_count += 1
            try:
                job = crawler.fetch_job(job_id, location=request.location)
                if job.company != crawler.company or job.job_id != job_id:
                    raise CrawlerError("Crawler returned a job with a mismatched identity")
            except CrawlBudgetReached:
                raise
            except CrawlerError as exc:
                result.errors.append(CrawlFailure("details", job_id, str(exc)))
                if isinstance(exc, RetryableCrawlerError):
                    result.retry_after = exc.retry_after
            else:
                # A local database failure is fatal; do not mislabel it as an upstream failure.
                saved = repository.save(job)
                result.saved_jobs.append(saved)
                category = classify(job, request.since_date, now=comparison_time)
                if category == "matching":
                    result.jobs.append(saved)
                elif category == "undated":
                    result.undated_jobs.append(saved)
                elif category == "older":
                    result.older_count += 1
                else:
                    result.future_count += 1
            result.scan_limit_reached = len(seen) >= request.max_jobs
            if on_progress:
                on_progress(result)
            if result.retry_after is not None:
                break
            if len(seen) >= request.max_jobs:
                break
    except CrawlBudgetReached as exc:
        result.scan_limit_reached = True
        result.warnings.append(str(exc))
    except CrawlerError as exc:
        result.errors.append(CrawlFailure("search", None, str(exc)))
        if isinstance(exc, RetryableCrawlerError):
            result.retry_after = exc.retry_after
    result.warnings.extend(crawler.warnings)
    result.scan_limit_reached = result.scan_limit_reached or crawler.scan_limit_reached
    result.scan_progress = crawler.scan_progress
    return result
