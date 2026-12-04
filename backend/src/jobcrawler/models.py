"""The common contract implemented by every company crawler."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from .dates import calendar_date, instant, validate_since_date


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class SearchRequest:
    query: str = "Software Engineer II"
    location: str = "india"
    include_remote: bool = True
    max_jobs: int = 25
    since_date: str | None = None

    def __post_init__(self) -> None:
        if self.max_jobs < 1:
            raise ValueError("max_jobs must be at least 1")
        validate_since_date(self.since_date)


@dataclass(frozen=True)
class Job:
    """Normalized latest snapshot. Missing optional values stay null, not invented."""

    company: str
    job_id: str
    title: str
    description: str
    job_url: str
    requisition_id: str | None = None
    posted_at: str | None = None
    locations: list[str] = field(default_factory=list)
    department: str | None = None
    work_site: str | None = None
    work_location: str | None = None
    employment_type: str | None = None
    role_type: str | None = None
    profession: str | None = None
    discipline: str | None = None
    travel: str | None = None
    insight_skills: list[str] | None = None
    insight_titles: list[str] | None = None
    fetched_at: str = field(default_factory=utc_now)
    employer_updated_at: str | None = None
    posted_on: str | None = None
    employer_updated_on: str | None = None

    def __post_init__(self) -> None:
        for name in ("company", "job_id", "title", "description", "job_url"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a nonempty string")
        if self.company != self.company.strip().casefold():
            raise ValueError("company must be a lowercase stable identifier")
        for value in (self.posted_on, self.employer_updated_on):
            if value is not None:
                calendar_date(value)
        if self.employer_updated_at is not None:
            instant(self.employer_updated_at)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SavedJob:
    id: int
    job: Job
    is_new: bool = field(default=False, compare=False)
    is_employer_updated: bool = field(default=False, compare=False)

    def to_dict(self) -> dict:
        return {"id": self.id, **self.job.to_dict()}
