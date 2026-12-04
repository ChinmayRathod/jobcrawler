"""Logging for the local web process."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from time import gmtime


def configure_logging(level: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    formatter = logging.Formatter(
        "%(asctime)sZ %(levelname)s %(name)s %(message)s", datefmt="%Y-%m-%dT%H:%M:%S",
    )
    formatter.converter = gmtime
    handlers = (logging.StreamHandler(), file_handler)
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=logging.WARNING, handlers=handlers, force=True)
    logging.getLogger("jobcrawler").setLevel(level)
    # Access logs include URLs and turn routine polling into console noise.
    logging.getLogger("werkzeug").disabled = True
    for name in ("urllib3", "requests"):
        external = logging.getLogger(name)
        external.handlers = [logging.NullHandler()]
        external.propagate = False
