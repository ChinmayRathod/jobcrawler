"""Helpers for published job feeds and structured public careers pages."""

import json
from html.parser import HTMLParser
from urllib.parse import urlparse

from .base import CrawlerError
from .common import text


def strings(value, name="locations"):
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
        raise CrawlerError(f"Expected a list of text values for {name}")
    return [x.strip() for x in value if x.strip()]


def matches(value, query):
    """Local filters use case-insensitive substring matching, not guessed geography."""
    return not query.strip() or query.strip().casefold() in value.casefold()


def public_url(value, hosts):
    value = text(value)
    parsed = urlparse(value or "")
    if parsed.scheme != "https" or parsed.hostname not in hosts or parsed.username or parsed.password:
        raise CrawlerError("The source returned an invalid public job URL")
    return value


class ScriptData(HTMLParser):
    def __init__(self, *, script_id=None, script_type=None):
        super().__init__(convert_charrefs=False)
        self.script_id, self.script_type = script_id, script_type
        self.active = False
        self.buffer = []
        self.values = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self.active = ((self.script_id is not None and attrs.get("id") == self.script_id)
                           or (self.script_type is not None and attrs.get("type") == self.script_type))
            self.buffer = []

    def handle_data(self, data):
        if self.active:
            self.buffer.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.active:
            try:
                self.values.append(json.loads("".join(self.buffer)))
            except ValueError as exc:
                raise CrawlerError("The public page contains invalid structured JSON") from exc
            self.active = False


def embedded_json(page, **selector):
    parser = ScriptData(**selector)
    parser.feed(page)
    if not parser.values:
        raise CrawlerError("The public page is missing its structured job data")
    return parser.values
