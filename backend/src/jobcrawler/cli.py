"""Command-line entry point; JSON goes to stdout and diagnostics to stderr."""

import argparse
import json
import logging
import math
import sqlite3
import sys
from pathlib import Path

from .providers import CRAWLERS
from .repository import JobRepository
from .service import crawl

def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _nonnegative_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("must be a finite nonnegative number")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Crawl jobs into SQLite and print normalized JSON.")
    parser.add_argument("--company", choices=CRAWLERS, default="microsoft")
    parser.add_argument("--query", help="override the crawler's default query")
    parser.add_argument("--since-date", help="inclusive employer posting/update cutoff: YYYY-MM-DD")
    parser.add_argument("--location", help="override the crawler's location; use an empty string for no location filter")
    parser.add_argument("--max-jobs", type=_positive_int, help="maximum unique jobs to attempt (crawler default: 25)")
    parser.add_argument("--include-remote", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--include-insights", action="store_true", help="fetch supplemental provider insights")
    parser.add_argument("--request-delay", type=_nonnegative_float, help="seconds between requests")
    parser.add_argument("--params-file", type=Path, help="JSON overrides for the selected crawler's PARAMETERS")
    parser.add_argument("--show-params", action="store_true", help="print effective parameters without crawling")
    parser.add_argument("--db", default="data/jobs.sqlite3", help="SQLite file (relative to working directory)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    parameters = None
    if args.params_file:
        try:
            parameters = json.loads(args.params_file.read_text(encoding="utf-8-sig"))
            if not isinstance(parameters, dict):
                raise ValueError("parameter file must contain a JSON object")
        except (OSError, ValueError) as exc:
            parser.error(f"Cannot load parameters: {exc}")
    try:
        with CRAWLERS[args.company](
            parameters=parameters, include_insights=args.include_insights, request_delay=args.request_delay,
        ) as crawler:
            request = crawler.search_request(query=args.query, location=args.location,
                                             include_remote=args.include_remote, max_jobs=args.max_jobs,
                                             since_date=args.since_date)
            if args.show_params:
                effective = {**getattr(crawler, "parameters", {}), **request.__dict__}
                if args.request_delay is not None:
                    effective["request_delay"] = args.request_delay
                print(json.dumps(effective, indent=2))
                return 0
            with JobRepository(args.db) as repository:
                result = crawl(crawler, repository, request)
    except ValueError as exc:
        parser.error(str(exc))
    except (sqlite3.Error, OSError) as exc:
        print(f"Local storage error: {exc}", file=sys.stderr)
        return 1
    # ASCII escaping keeps redirected JSON valid on Windows with any console encoding.
    print(json.dumps(result.to_dict(), indent=2))
    return 0 if result.status == "complete" else 1
