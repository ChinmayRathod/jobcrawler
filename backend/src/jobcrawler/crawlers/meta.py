"""Meta's public sitemap and JobPosting JSON-LD, with bounded local filtering."""

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from ..text import html_to_text
from .base import CrawlBudgetReached, CrawlerError, RetryableCrawlerError
from .common import HttpCrawler, identity, make_job, obj, rows, text, timestamp, unique
from .parameters import integer
from .public_feeds import embedded_json, matches

PARAMETERS = {
    "since_date": None,
    "query": "Software Engineer", "location": "india", "include_remote": True,
    "max_jobs": 25, "max_pages": 100, "timeout": 30, "request_delay": 0.5,
    # One detail page per candidate. The UI persists progress; CLI can use start_index.
    "max_scan_jobs": 50, "start_index": 0,
    "search_params": {}, "detail_params": {},
    "country_names": {"IN": "India", "US": "United States", "GB": "United Kingdom", "CA": "Canada"},
}


class MetaCrawler(HttpCrawler):
    company = "meta"
    supports_search_state = True
    DEFAULT_PARAMETERS = PARAMETERS
    SITEMAP = "https://www.metacareers.com/jobsearch/sitemap.xml"
    JOB_BASE = "https://www.metacareers.com/profile/job_details/"

    def search(self, request=None):
        request = self._request(request)
        limit = integer(self.parameters["max_scan_jobs"], "max_scan_jobs", minimum=1)
        start = integer(self.parameters["start_index"], "start_index")
        try:
            root = ET.fromstring(self._html(self.SITEMAP, params=self.parameters["search_params"]))
        except ET.ParseError as exc:
            raise CrawlerError("Meta did not return a valid jobs sitemap") from exc
        if root.tag.rsplit("}", 1)[-1] != "urlset":
            raise CrawlerError("Meta changed its jobs sitemap format")
        ids = []
        for element in root.iter():
            if element.tag.rsplit("}", 1)[-1] == "loc":
                match = re.fullmatch(re.escape(self.JOB_BASE) + r"(\d+)/?", element.text or "")
                if not match:
                    raise CrawlerError("Meta sitemap contains an unexpected job URL")
                ids.append(match.group(1))
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise CrawlerError("Meta jobs sitemap has no entries; coverage cannot be established")
        pending = self._pending_ids(ids, start)
        self.search_state = {"version": 1, "known_ids": ids, "remaining_ids": pending}
        self.scan_progress = {"examined": 0, "total": len(ids), "remaining": len(pending), "limit": limit}
        self._jobs = {}
        count = 0
        for index, job_id in enumerate(pending[:limit]):
            self.scan_progress["examined"] += 1
            try:
                job = self.fetch_job(job_id)
            except (CrawlBudgetReached, RetryableCrawlerError):
                # Retry the same candidate after the provider's cooldown.
                raise
            except CrawlerError:
                # Report the failure, but don't let a stale/invalid page block every later run.
                self._advance(pending[index + 1:])
                raise
            self._advance(pending[index + 1:])
            if matches(job.title, request.query) and matches("; ".join(job.locations), request.location):
                count += 1
                if count >= request.max_jobs:
                    self._report_scan_limit()
                yield job_id
                if count >= request.max_jobs:
                    return
        self._report_scan_limit()

    def _pending_ids(self, ids, start):
        previous = self.search_state
        if previous is None:
            return ids[start:]
        if (not isinstance(previous, dict) or previous.get("version") != 1
                or any(not isinstance(previous.get(key), list)
                       or any(not isinstance(value, str) or not re.fullmatch(r"\d+", value)
                              for value in previous[key]) for key in ("known_ids", "remaining_ids"))):
            raise CrawlerError("Meta saved scan state is invalid")
        available, known = set(ids), set(previous["known_ids"])
        new_ids = [job_id for job_id in ids if job_id not in known]
        remaining = [job_id for job_id in previous["remaining_ids"] if job_id in available]
        if not remaining:
            # Begin the next pass to detect changes to existing listings as well.
            remaining = ids
        # Prioritize newly appearing IDs, and survive sitemap reordering/removals.
        return list(dict.fromkeys(new_ids + remaining))

    def _advance(self, remaining):
        self.search_state["remaining_ids"] = remaining
        self.scan_progress["remaining"] = len(remaining)

    def _report_scan_limit(self):
        if self.scan_progress["remaining"]:
            self.scan_limit_reached = True
            self.warnings.append(
                f"Examined {self.scan_progress['examined']} candidate pages in this check; "
                f"{self.scan_progress['remaining']} sitemap entries remain in this pass. "
                "Coverage is limited by the scan budget."
            )

    def fetch_job(self, job_id, *, location=""):
        job_id = identity(job_id)
        if not re.fullmatch(r"\d+", job_id):
            raise ValueError("Meta job IDs must contain digits only")
        if job_id in getattr(self, "_jobs", {}):
            return self._jobs[job_id]
        url = self.JOB_BASE + job_id + "/"
        page = self._html(url, params=self.parameters["detail_params"])
        if not re.search(r'<link\b[^>]*rel="canonical"[^>]*href="' + re.escape(url) + r'"', page, re.I):
            raise CrawlerError("Meta job page is unavailable or has a mismatched canonical URL")
        values = embedded_json(page, script_type="application/ld+json")
        jobs = [x for x in values if isinstance(x, dict) and x.get("@type") == "JobPosting"]
        if len(jobs) != 1:
            raise CrawlerError("Meta page is missing its JobPosting record")
        d = jobs[0]
        valid_through = timestamp(d.get("validThrough"))
        if valid_through and datetime.fromisoformat(valid_through) <= datetime.now(timezone.utc):
            raise CrawlerError(f"Meta job {job_id} has expired")
        locations = []
        places = d.get("jobLocation") or []
        if isinstance(places, dict):
            places = [places]
        for place in rows(places, "jobLocation"):
            address = obj(place.get("address") or {}, "address")
            country = text(address.get("addressCountry"))
            country = self.parameters["country_names"].get(country, country)
            name = text(place.get("name")) or ", ".join(unique([text(address.get("addressLocality")), text(address.get("addressRegion"))]))
            locations.append(", ".join(unique([name, country])))
        sections = [text(d.get("description")) or ""]
        for key, label in [("responsibilities", "Responsibilities"), ("qualifications", "Qualifications")]:
            content = text(d.get(key))
            if content:
                sections.extend([label, content.replace("&nbsp;", "\n")])
        job = make_job(company=self.company, job_id=job_id, requisition_id=job_id,
                       title=text(d.get("title")), description=html_to_text("\n".join(sections)),
                       job_url=url, posted_at=timestamp(d.get("datePosted")), locations=unique(locations),
                       employment_type=text(d.get("employmentType")), work_location=text(d.get("jobLocationType")))
        if not hasattr(self, "_jobs"):
            self._jobs = {}
        self._jobs[job_id] = job
        return job
