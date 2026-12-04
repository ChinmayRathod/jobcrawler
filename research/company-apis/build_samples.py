"""Offline mapping proof using captured public fields and the real crawler model.

Run from any directory: python research/company-apis/build_samples.py
This makes no network requests and writes no production database.
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "backend" / "src"))

from jobcrawler.models import Job  # noqa: E402
from jobcrawler.repository import JobRepository  # noqa: E402
from jobcrawler.service import CrawlResult  # noqa: E402
from jobcrawler.text import html_to_text  # noqa: E402


def place(value):
    return ", ".join(str(value[k]) for k in ("city", "state", "country") if value.get(k))


def unique(values):
    return list(dict.fromkeys(v for v in values if v))


def text(*parts):
    return html_to_text("\n".join(p for p in parts if p))


def normalize(company, capture):
    d = capture["detail"]
    if company in {"oracle", "jpmorgan", "amex"}:
        return Job(
            company=company, job_id=d["Id"], requisition_id=d["Id"], title=d["Title"],
            description=text(d["ExternalDescriptionStr"], d["ExternalResponsibilitiesStr"],
                             d["ExternalQualificationsStr"]),
            job_url=capture["public_job_url"], posted_at=d["ExternalPostedStartDate"],
            locations=unique([d["PrimaryLocation"], *[x["Name"] for x in d["secondaryLocations"]]]),
            department=d.get("Department") or None,
            employment_type=d.get("JobSchedule") or None,
            work_location=(d.get("WorkplaceType") or "").lower() or None,
            profession=d.get("JobFunction") or None,
        )
    if company == "amazon":
        locations = [json.loads(x) if isinstance(x, str) else x for x in d["locations"]]
        work_types = {x.get("type") for x in locations}
        work_type = next(iter(work_types)) if len(work_types) == 1 else None
        return Job(
            company=company, job_id=d["id_icims"], requisition_id=d["id_icims"], title=d["title"],
            description=text(d["description"], "Basic qualifications", d["basic_qualifications"],
                             "Preferred qualifications", d["preferred_qualifications"]),
            job_url=urljoin("https://www.amazon.jobs", d["job_path"]),
            # The repository contract requires UTC timestamps. This source only gives a date.
            posted_at=None,
            locations=unique([x.get("location") or x.get("locationNonStemming") for x in locations]
                             or [d.get("location")]),
            employment_type=d.get("job_schedule_type"), profession=d.get("job_category"),
            discipline=d.get("job_family"),
            work_location={"ONSITE": "onsite", "REMOTE": "remote", "HYBRID": "hybrid"}.get(work_type),
        )
    if company == "goldman_sachs":
        identity = d["externalSource"]["sourceId"]
        return Job(
            company=company, job_id=identity, requisition_id=identity, title=d["jobTitle"],
            description=text(d["descriptionHtml"]),
            job_url="https://higher.gs.com/roles/" + identity,
            locations=unique(place(x) for x in d["locations"]), department=d.get("division"),
            profession=d.get("jobFunction") or None,
            employment_type=(d.get("jobType") or {}).get("description"),
        )
    if company == "walmart":
        primary = d.get("primaryLocation") or {}
        primary = {**primary, "state": primary.get("state") or primary.get("stateCode")}
        # Full posting already includes qualifications; avoid appending duplicate sections.
        description = d.get("jobPostingDescription") or "\n".join(
            [d.get("description") or "", *(d.get("minimumQualification") or []),
             *(d.get("preferredQualification") or [])]
        )
        return Job(
            company=company, job_id=d["jobId"], requisition_id=d["jobId"],
            title=d["jobPostingTitle"], description=text(description),
            job_url="https://careers.walmart.com/us/en/jobs/" + d["jobId"],
            posted_at=d.get("jobPostingStartDate"),
            locations=unique([place(primary), *[place(x) for x in d.get("additionalLocations") or []]]),
            employment_type="; ".join(x["value"] for x in d.get("employmentTypes") or []) or None,
        )
    raise ValueError(company)


def main():
    captures = json.loads((HERE / "captured-fields.json").read_text(encoding="utf-8"))
    captured_at = datetime.fromtimestamp(
        (HERE / "captured-fields.json").stat().st_mtime, timezone.utc
    ).isoformat(timespec="seconds")
    reports = []
    with JobRepository(":memory:") as repository:
        for company, capture in captures.items():
            mapped = normalize(company, capture)
            job = Job(**{**mapped.to_dict(), "fetched_at": captured_at})
            saved = repository.save(job)
            restored = repository.get(company, job.job_id)
            if restored is None or restored.to_dict() != saved.to_dict():
                raise RuntimeError(f"SQLite round trip failed for {company}")
            if repository.save(job).id != saved.id:
                raise RuntimeError(f"Identity was not stable for {company}")
            reports.append(CrawlResult(company=company, jobs=[saved]).to_dict())
    (HERE / "normalized-samples.json").write_text(
        json.dumps(reports, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Validated {len(reports)} Job records, SQLite round trips, and stable upserts.")
    print("Sample envelope status describes successful captured-record mapping, not a full live crawl.")


if __name__ == "__main__":
    main()
