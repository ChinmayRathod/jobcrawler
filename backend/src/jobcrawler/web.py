"""Local-only web application. Launch with python -m jobcrawler.web."""

import argparse
import atexit
import json
import logging
import secrets
import socket
import sqlite3
import threading
import webbrowser
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from .checks import CheckRunner, CheckUnavailable
from .alerts import AlertManager
from .telegram import TelegramError
from .crawlers.parameters import search_request
from .logging_setup import configure_logging
from .models import SearchRequest
from .dates import INDIA, classify, now_utc, validate_since_date, yesterday
from .providers import COMPANY_NAMES, CRAWLERS
from .repository import JobRepository


logger = logging.getLogger("jobcrawler.web")


def create_app(database="data/jobs.sqlite3", *, providers=None, start_scheduler=False, telegram=None, tokens=None,
               crawl_workers=4, crawl_cadence=900, crawl_attempts=250, crawl_seconds=180, upstream_groups=None,
               provider_limits=None):
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=4096, TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
                      LOCAL_TOKEN=secrets.token_urlsafe(32))
    database = str(Path(database).resolve())
    providers = CRAWLERS if providers is None else providers
    runner = CheckRunner(database, providers, workers=crawl_workers, cadence=crawl_cadence,
                         attempts=crawl_attempts, seconds=crawl_seconds, groups=upstream_groups,
                         provider_limits=provider_limits)
    app.extensions["check_runner"] = runner
    atexit.register(runner.close)
    alerts = AlertManager(database, runner, telegram=telegram, tokens=tokens)
    app.extensions["alert_manager"] = alerts
    atexit.register(alerts.close)
    alerts.prune_startup_history()
    if start_scheduler:
        alerts.start()

    @app.before_request
    def protect_local_actions():
        if request.method == "POST" and not secrets.compare_digest(
            request.headers.get("X-Local-Token", ""), app.config["LOCAL_TOKEN"],
        ):
            return jsonify(error="Please reload the application before starting a check."), 403

    @app.after_request
    def response_headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    @app.errorhandler(sqlite3.Error)
    def database_error(error):
        logger.error("database.error error_type=%s", type(error).__name__)
        return jsonify(error="The local database is unavailable. Check the application terminal for details."), 500

    @app.errorhandler(Exception)
    def unexpected_error(error):
        logger.error("web.error endpoint=%s error_type=%s", request.endpoint, type(error).__name__)
        return jsonify(error="The local application could not complete the request."), 500

    def selected_company(value):
        if not isinstance(value, str) or (value != "all" and value not in providers):
            raise ValueError("Select a supported company.")
        return value

    def company_options():
        return [{
            "id": key, "name": COMPANY_NAMES.get(key, key.replace("_", " ").title()),
            "defaults": search_request(getattr(provider, "DEFAULT_PARAMETERS", {})).__dict__,
            "supports_remote_filter": getattr(provider, "supports_remote_filter", False),
        } for key, provider in providers.items()]

    @app.get("/")
    @app.get("/applied")
    def index():
        return render_template("index.html", token=app.config["LOCAL_TOKEN"],
                               applied_page=request.path == "/applied", companies=company_options(),
                               default_since_date=yesterday(), today_date=now_utc().astimezone(INDIA).date().isoformat())

    @app.get("/alerts")
    def alerts_page():
        return render_template("alerts.html", token=app.config["LOCAL_TOKEN"], companies=company_options())

    @app.get("/api/alerts")
    def alert_status():
        return jsonify(alerts.status())

    def alert_action(action):
        try:
            action()
            return jsonify(alerts.status())
        except (ValueError, TelegramError) as exc:
            return jsonify(error=str(exc)), 400

    @app.post("/api/alerts")
    def save_alerts():
        return alert_action(lambda: alerts.save(request.get_json()))

    @app.post("/api/alerts/check")
    def check_alerts():
        return alert_action(alerts.request_check)

    @app.post("/api/alerts/test")
    def test_telegram():
        return alert_action(alerts.test_message)

    @app.post("/api/alerts/deliveries/<int:delivery_id>/retry")
    def retry_delivery(delivery_id):
        data = request.get_json()
        if not isinstance(data, dict):
            return jsonify(error="Send a JSON object."), 400
        return alert_action(lambda: alerts.retry(delivery_id, allow_duplicate=data.get("allow_duplicate", False)))

    @app.post("/api/alerts/telegram/chats")
    def telegram_chats():
        data = request.get_json()
        try:
            if not isinstance(data, dict) or not isinstance(data.get("bot_token", ""), str):
                raise ValueError("Enter a bot token first.")
            token = data.get("bot_token", "").strip() or alerts.tokens.get()
            if not token:
                raise ValueError("Enter a bot token first.")
            return jsonify(chats=alerts.telegram.chats(token))
        except (ValueError, TelegramError) as exc:
            return jsonify(error=str(exc)), 400

    @app.get("/diagnostics")
    def diagnostics_page():
        return render_template("diagnostics.html")

    @app.get("/api/diagnostics")
    def diagnostics():
        data = runner.diagnostics(alerts.scheduled_companies())
        data["running"] = [{"company": key, "name": COMPANY_NAMES.get(key, key)} for key in data["running"]]
        for item in (*data["schedule"], *data["recent"]):
            item["name"] = COMPANY_NAMES.get(item["company"], item["company"])
        return jsonify(data)

    @app.get("/api/companies")
    def companies():
        return jsonify(companies=company_options())

    @app.get("/api/workspace")
    def workspace():
        try:
            company = selected_company(request.args.get("company", "microsoft"))
            view = request.args.get("view", "opportunities")
            if view not in {"opportunities", "applied"}:
                raise ValueError("Choose opportunities or applied jobs.")
            since_date = request.args.get("since_date") or None
            validate_since_date(since_date)
            if view == "applied":
                since_date = None
            with JobRepository(database) as repository:
                collection = repository.list_jobs(None if company == "all" else company, applied=None,
                                                  sort=request.args.get("sort", "employer_activity_desc" if since_date else "posted_desc"))
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        latest_checks = [check for check in runner.latest_by_company()
                         if company == "all" or check["company"] == company]
        new_keys = {(job["company"], job["job_id"]) for check in latest_checks for job in check["new_jobs"]}
        checked_keys = {(job["company"], job["job_id"]) for check in latest_checks for job in check["saved_jobs"]}
        comparison_time = now_utc()
        for job in collection:
            job["date_status"] = classify(job, since_date, now=comparison_time)
            job["is_new"] = (job["company"], job["job_id"]) in new_keys
            job["in_latest_check"] = (job["company"], job["job_id"]) in checked_keys
        available = [job for job in collection if job["applied_at"] is None]
        matching = [job for job in available if job["date_status"] == "matching"]
        undated = [job for job in available if job["date_status"] == "undated"]
        jobs = [job for job in collection if job["applied_at"]] if view == "applied" else matching
        if request.args.get("sort") == "new_first":
            jobs.sort(key=lambda job: not job["is_new"])
        return jsonify(jobs=jobs, undated_jobs=undated, since_date=since_date, date_timezone="Asia/Kolkata",
                       checks=runner.history(company), active_check=runner.active(),
                       latest_checks=latest_checks,
                       counts={"available": len(matching),
                               "applied": sum(job["applied_at"] is not None for job in collection),
                               "new": sum(job["is_new"] for job in matching),
                               "undated": len(undated),
                               "older": sum(job["date_status"] == "older" for job in available),
                               "future": sum(job["date_status"] == "future" for job in available)})

    @app.get("/api/jobs/<company>/<job_id>")
    def job_detail(company, job_id):
        with JobRepository(database) as repository:
            saved = repository.get(company, job_id)
            metadata = repository.state(company, job_id)
        if saved is None:
            return jsonify(error="This saved job could not be found."), 404
        return jsonify({**saved.to_dict(), **metadata})

    @app.post("/api/jobs/<company>/<job_id>/applied")
    def applied_status(company, job_id):
        data = request.get_json()
        if not isinstance(data, dict) or type(data.get("applied")) is not bool:
            return jsonify(error="Applied must be true or false."), 400
        with JobRepository(database) as repository:
            if not repository.set_applied(company, job_id, data["applied"]):
                return jsonify(error="This saved job could not be found."), 404
            return jsonify(repository.state(company, job_id))

    @app.post("/api/checks")
    def start_check():
        data = request.get_json()
        try:
            if not isinstance(data, dict):
                raise ValueError("Send a JSON object with the search options.")
            company = selected_company(data.get("company"))
            defaults = SearchRequest(query="Software Engineer") if company == "all" else search_request(
                getattr(providers[company], "DEFAULT_PARAMETERS", {}))
            query, location = data.get("query", defaults.query), data.get("location", defaults.location)
            if not isinstance(query, str) or not isinstance(location, str) or len(query) > 200 or len(location) > 200:
                raise ValueError("Search and location must each contain at most 200 characters.")
            limit = data.get("max_jobs", defaults.max_jobs)
            if type(limit) is not int or not 1 <= limit <= 200:
                raise ValueError("Choose between 1 and 200 jobs per check.")
            include_remote = data.get("include_remote", defaults.include_remote)
            if type(include_remote) is not bool:
                raise ValueError("Include remote must be true or false.")
            if company == "all" and not include_remote and not all(
                getattr(provider, "supports_remote_filter", False) for provider in providers.values()
            ):
                raise ValueError("Remote exclusion is not supported by every company. Include remote when checking all companies.")
            options = SearchRequest(query.strip(), location.strip(), include_remote, limit,
                                    since_date=data.get("since_date", defaults.since_date))
            revision, alert_companies = alerts.manual_capture_settings()
            check = runner.start(company, options, revision=revision, alert_companies=alert_companies)
            return jsonify(check), 202
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except CheckUnavailable as exc:
            return jsonify(error=str(exc), active_id=exc.active_id, retry_at=exc.retry_at), 429 if exc.retry_at else 409

    @app.get("/api/checks/<check_id>")
    def check_status(check_id):
        check = runner.get(check_id)
        return (jsonify(check), 200) if check else (jsonify(error="Check not found."), 404)

    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description="Open the local Job Scout application.")
    parser.add_argument("--db", default="data/jobs.sqlite3")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--crawl-workers", type=int, default=4)
    parser.add_argument("--crawl-cadence", type=int, default=900)
    parser.add_argument("--crawl-attempts", type=int, default=250)
    parser.add_argument("--crawl-seconds", type=int, default=180)
    parser.add_argument("--crawl-config", type=Path, help="JSON file with upstream_groups and provider_limits")
    parser.add_argument("--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO")
    parser.add_argument("--log-file", type=Path, default=Path("data/logs/job-scout.log"))
    args = parser.parse_args(argv)
    if min(args.crawl_workers, args.crawl_cadence, args.crawl_attempts, args.crawl_seconds) < 1:
        parser.error("Crawl worker count, cadence, and budgets must be positive.")
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    crawl_config = {}
    if args.crawl_config:
        try:
            crawl_config = json.loads(args.crawl_config.read_text(encoding="utf-8-sig"))
            if not isinstance(crawl_config, dict) or crawl_config.keys() - {"upstream_groups", "provider_limits"}:
                raise ValueError("Use upstream_groups and provider_limits objects.")
            groups = crawl_config.get("upstream_groups", {})
            limits = crawl_config.get("provider_limits", {})
            if not isinstance(groups, dict) or any(not host or not isinstance(group, str) or not group
                                                   for host, group in groups.items()):
                raise ValueError("Upstream groups must map hostnames to group names.")
            if not isinstance(limits, dict) or any(
                key not in CRAWLERS or not isinstance(limit, dict)
                or limit.keys() - {"cadence", "attempts", "seconds"}
                or any(type(value) is not int or value < 1 for value in limit.values())
                for key, limit in limits.items()
            ):
                raise ValueError("Provider limits must map registered companies to positive integer budgets.")
            crawl_config["upstream_groups"] = {host.lower(): group for host, group in groups.items()}
        except (OSError, ValueError) as exc:
            parser.error(f"Invalid crawl configuration: {exc}")
    # Windows can let Werkzeug processes share a port, leaving an older app
    # serving requests. Check before opening the database or browser.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", args.port))
    except OSError as exc:
        parser.error(
            f"Cannot start on port {args.port}: {exc}. "
            "Stop the existing application with Ctrl+C in its terminal, then launch again. "
            "To use another port, pass --port with a different number."
        )
    try:
        configure_logging(args.log_level, args.log_file)
    except OSError as exc:
        parser.error(f"Cannot open the application log: {exc}")
    logger.info("app.starting host=127.0.0.1 port=%d workers=%d cadence_seconds=%d attempt_budget=%d "
                "time_budget_seconds=%d", args.port, args.crawl_workers, args.crawl_cadence,
                args.crawl_attempts, args.crawl_seconds)
    app = create_app(args.db, start_scheduler=True, crawl_workers=args.crawl_workers,
                     crawl_cadence=args.crawl_cadence, crawl_attempts=args.crawl_attempts,
                     crawl_seconds=args.crawl_seconds, **crawl_config)
    if args.open_browser:
        timer = threading.Timer(1, lambda: webbrowser.open(f"http://127.0.0.1:{args.port}"))
        timer.daemon = True
        timer.start()
    try:
        app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False, threaded=True)
    finally:
        logger.info("app.stopping")
        app.extensions["alert_manager"].close()
        app.extensions["check_runner"].close()
        logger.info("app.stopped")


if __name__ == "__main__":
    main()
