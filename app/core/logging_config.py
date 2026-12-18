"""Logging for the API and the worker: readable text, or one JSON object per line.

Safety rules, in order of importance:
  * Webhook tokens in "/hook/<token>" are masked (TokenMaskingFilter).
  * Only a short list of identifier fields is ever added to a JSON line
    (ALLOWED_FIELDS). Bodies, headers, passwords and secrets are never fields.
  * An exception is logged as its class name and the place it happened, not
    its message and not its traceback: database errors carry SQL parameters,
    and HTTP errors carry URLs, either of which can hold secrets.
"""

import json
import logging
import re
import sys
from datetime import UTC, datetime

from app.core.logging_filters import TokenMaskingFilter, install_token_masking
from app.core.request_context import current_request_id

# Identifiers that may appear on a log line, passed as logging's `extra=`.
ALLOWED_FIELDS = (
    "worker_id", "job_id", "delivery_id", "capture_id", "hook_id",
    "attempt", "max_attempts", "outcome", "status_code", "duration_ms",
    "run_id", "captures_deleted",
)


class RequestIdFilter(logging.Filter):
    """Copies the current request id onto every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", None):
            record.request_id = current_request_id()
        return True


def _exception_summary(record: logging.LogRecord) -> dict[str, str]:
    if not record.exc_info or record.exc_info[0] is None:
        return {}
    exc_type, _, tb = record.exc_info
    where = ""
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    if tb is not None:
        # Only the file NAME, never the folder (works for both / and \\ paths, so also on Windows).
        file_name = re.split(r"[\\/]", tb.tb_frame.f_code.co_filename)[-1]
        where = f"{file_name}:{tb.tb_lineno}"
    return {"exc_type": exc_type.__name__, "exc_where": where}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if getattr(record, "request_id", None):
            payload["request_id"] = record.request_id
        for field in ALLOWED_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        payload.update(_exception_summary(record))
        return json.dumps(payload, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)  # includes the traceback when there is one
        extras = [f"{f}={getattr(record, f)}" for f in ("request_id", *ALLOWED_FIELDS) if getattr(record, f, None) is not None]
        return f"{line} [{' '.join(extras)}]" if extras else line

    def formatException(self, exc_info) -> str:  # noqa: N802 (logging API name)
        # Same rule as JSON: no message, no traceback.
        summary = _exception_summary(logging.makeLogRecord({"exc_info": exc_info}))
        return f"{summary.get('exc_type', 'Error')} at {summary.get('exc_where', '?')}"


def configure_logging(log_level: str = "INFO", log_format: str = "text") -> None:
    """Set up the root logger and make uvicorn use the same format."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if log_format == "json" else TextFormatter())
    handler.addFilter(RequestIdFilter())
    handler.addFilter(TokenMaskingFilter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(log_level)

    # uvicorn installs its own handlers; route its records through ours instead.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
    install_token_masking()
    # httpx logs every request at INFO, URL included. A relay URL can carry an
    # API key in its query string, so those lines must never reach the log.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
