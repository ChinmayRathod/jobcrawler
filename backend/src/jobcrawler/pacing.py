"""Request budgets and shared upstream admission for background crawls."""
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from math import ceil
from random import uniform
from threading import Condition
from time import monotonic
from urllib.parse import urlsplit

from requests.adapters import HTTPAdapter

from .crawlers.base import CrawlBudgetReached, RateLimitError, RetryableCrawlerError


logger = logging.getLogger(__name__)


class UpstreamPacer:
    def __init__(self, load, save, *, groups=None, clock=None, timer=monotonic):
        self.load = load
        self.save = save
        self.groups = groups or {}
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.timer = timer
        self.condition = Condition()
        self.active = set()
        self.ready = {}
        self.strikes = {}

    def group(self, url):
        host = urlsplit(url).hostname
        return self.groups.get(host, host)

    @contextmanager
    def admit(self, group, delay, deadline, stopped):
        with self.condition:
            while True:
                if stopped.is_set() or self.timer() >= deadline:
                    raise CrawlBudgetReached("Crawl time budget reached or shutdown requested.")
                until = self.load(group)
                if until:
                    remaining = ceil((datetime.fromisoformat(until) - self.clock()).total_seconds())
                    if remaining > 0:
                        raise RateLimitError("Upstream is cooling down.", remaining)
                wait = self.ready.get(group, 0) - self.timer()
                if group not in self.active and wait <= 0:
                    self.active.add(group)
                    self.ready[group] = self.timer() + delay
                    break
                self.condition.wait(min(max(wait, 0.05), 0.25))
        try:
            yield
        finally:
            with self.condition:
                self.active.remove(group)
                self.condition.notify_all()

    def cooldown(self, group, header, *, status=429):
        with self.condition:
            strikes = self.strikes.get(group, 0) + 1
            self.strikes[group] = strikes
            delay = min(900, ceil(60 * 2 ** min(strikes - 1, 4) * uniform(1, 1.2)))
            if header:
                try:
                    delay = max(1, int(header))
                except (TypeError, ValueError):
                    try:
                        delay = max(1, ceil((parsedate_to_datetime(header) - self.clock()).total_seconds()))
                    except (TypeError, ValueError, OverflowError):
                        pass
            retry_at = (self.clock() + timedelta(seconds=delay)).isoformat()
            self.save(group, retry_at)
            logger.warning("upstream.cooldown status=%d retry_at=%s", status, retry_at)
            return delay


class PacedAdapter(HTTPAdapter):
    """Requests invokes send separately for each redirect hop."""
    def __init__(self, pacer, stopped, delay, *, attempts, seconds):
        super().__init__(max_retries=0)
        self.pacer = pacer
        self.stopped = stopped
        self.delay = delay
        self.attempts = attempts
        self.remaining = attempts
        self.deadline = pacer.timer() + seconds

    def send(self, request, **kwargs):
        group = self.pacer.group(request.url)
        for retry in range(2):
            if retry:
                self.stopped.wait(0.5)
            if self.remaining <= 0:
                raise CrawlBudgetReached("Outbound request budget reached.")
            with self.pacer.admit(group, self.delay, self.deadline, self.stopped):
                self.remaining -= 1
                left = self.deadline - self.pacer.timer()
                kwargs["timeout"] = max(0.001, min(kwargs.get("timeout") or left, left))
                response = super().send(request, **kwargs)
                if response.status_code == 429:
                    delay = self.pacer.cooldown(group, response.headers.get("Retry-After"))
                    response.close()
                    raise RateLimitError("Upstream is rate limiting requests (HTTP 429).", delay)
                if response.status_code not in (500, 502, 503, 504):
                    return response
                if response.status_code in (500, 502, 504) and not retry:
                    response.close()
                    continue
                if response.status_code != 503:
                    if not kwargs.get("stream"):
                        response.content
                    if retry:
                        return response
                    response.close()
                    continue
                header = response.headers.get("Retry-After")
                response.close()
                if retry or header:
                    delay = self.pacer.cooldown(group, header, status=503)
                    raise RetryableCrawlerError("Upstream temporarily unavailable (HTTP 503).", delay)
        raise AssertionError("Unreachable")
