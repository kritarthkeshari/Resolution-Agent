"""
log.py — structured JSON logging for the Resolution Agent

Decision-Making Resolution Agent
Author: Kritarth Keshari

WHY THIS EXISTS
---------------
print() output is unstructured, has no level, and in the web server most of it
is switched off (run_agent(verbose=False)). When something fails in production
you need to answer: which request? which session? which layer? how long did it
take? This module turns every log line into ONE JSON object so a log platform
(AWS CloudWatch Logs Insights, Grafana Loki, ...) can filter, count and graph
them:

    {"timestamp": "2026-12-09T10:15:02.114Z", "level": "INFO",
     "event": "http_request", "logger": "resolution.api",
     "request_id": "9f2c...", "session_id": "b81e...",
     "method": "POST", "path": "/api/resolve", "http_status": 200,
     "duration_ms": 20.4}

Only the standard library `logging` package is used — nothing to install.

HOW TO USE IT
-------------
    from log import get_logger
    logger = get_logger("tools")
    logger.info("tool_call", tool="lookup_order", duration_ms=12.3)
    logger.warning("rate_limited", retry_after=30)
    logger.exception("tool_execution_failed", tool="process_refund")  # + traceback

The first argument is the EVENT NAME (a stable snake_case identifier you can
filter on); everything else becomes a JSON field.

REQUEST CONTEXT
---------------
`log_context(request_id=..., session_id=...)` binds fields to every log line
emitted inside it — including in deeper layers (agent loop, dispatcher, DB)
that never see the HTTP request. It is built on `contextvars`, so it is safe
across concurrent requests. Worker threads do NOT inherit it automatically:
start them with `contextvars.copy_context().run(...)` (see app.py / agent.py).

PRIVACY
-------
Logs are shipped to third-party systems and kept for a long time, so they must
never hold secrets or raw customer data. Every field passes through `redact()`:
  * keys that look like secrets (api_key, password, token, ...) -> "[REDACTED]"
  * free-text keys (message, reason, text) -> "<N chars>" (length only)
  * any e-mail address in any string -> "b***@gmail.com"

CONFIGURATION (environment)
---------------------------
    LOG_LEVEL   DEBUG | INFO | WARNING | ERROR      (default INFO)
    LOG_FILE    path of a rotating JSON log file    (default logs/app.log;
                set to "" / "off" to log to stdout only)

Stdout is the important sink: a container platform (Docker, ECS, the
CloudWatch agent) collects stdout with no code changes.
"""

import contextvars
import json
import logging
import os
import re
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

ROOT_LOGGER = "resolution"

# Fields bound to the current request / session (see log_context()).
_CONTEXT: contextvars.ContextVar = contextvars.ContextVar("log_context", default={})

# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------
_SECRET_KEYS = {"api_key", "apikey", "password", "secret", "token", "authorization", "cookie"}
_FREE_TEXT_KEYS = {"message", "reason", "text", "body"}
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")


def mask_email(value):
    """'bob@gmail.com' -> 'b***@gmail.com' (applied to any string)."""
    return _EMAIL_RE.sub(r"\1***\2", value)


def redact(value, key=None):
    """Recursively scrub secrets, free text and e-mail addresses from a value."""
    k = (key or "").lower()
    # Exact names or a *_key / *_token style suffix — NOT a substring match, so
    # metrics like input_tokens / output_tokens are left alone.
    if k and (k in _SECRET_KEYS or k.endswith(tuple("_" + s for s in _SECRET_KEYS)) or k.endswith("_key")):
        return "[REDACTED]"
    if k in _FREE_TEXT_KEYS and isinstance(value, str):
        return f"<{len(value)} chars>"
    if isinstance(value, dict):
        return {kk: redact(vv, kk) for kk, vv in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return mask_email(value)
    return value


# ---------------------------------------------------------------------------
# Request context
# ---------------------------------------------------------------------------
@contextmanager
def log_context(**fields):
    """Bind fields (request_id, session_id, ...) to every log line inside."""
    merged = {**_CONTEXT.get(), **{k: v for k, v in fields.items() if v is not None}}
    token = _CONTEXT.set(merged)
    try:
        yield
    finally:
        _CONTEXT.reset(token)


def bind_context(**fields):
    """Non-contextmanager form of log_context(); returns a token for unbind()."""
    return _CONTEXT.set({**_CONTEXT.get(), **{k: v for k, v in fields.items() if v is not None}})


def unbind_context(token):
    _CONTEXT.reset(token)


def current_context():
    return dict(_CONTEXT.get())


# ---------------------------------------------------------------------------
# Formatter
# ---------------------------------------------------------------------------
class JsonFormatter(logging.Formatter):
    """Render each record as a single-line JSON object."""

    def format(self, record):
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "event": record.getMessage(),
            "logger": record.name,
        }
        payload.update(getattr(record, "ctx", None) or {})
        payload.update(redact(getattr(record, "fields", None) or {}))
        if record.exc_info and record.exc_info[0] is not None:
            payload["exc_type"] = record.exc_info[0].__name__
            payload["exc_message"] = mask_email(str(record.exc_info[1]))
            payload["traceback"] = mask_email(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


class _ContextFilter(logging.Filter):
    """Snapshot the request context onto the record at emit time (same thread)."""

    def filter(self, record):
        if not hasattr(record, "ctx"):
            record.ctx = current_context()
        return True


# ---------------------------------------------------------------------------
# Logger facade: logger.info("event_name", field=value, ...)
# ---------------------------------------------------------------------------
class EventLogger:
    def __init__(self, logger):
        self._logger = logger

    def _log(self, level, event, exc_info=None, **fields):
        if self._logger.isEnabledFor(level):
            self._logger.log(level, event, exc_info=exc_info, extra={"fields": fields},
                             stacklevel=3)

    def debug(self, event, **fields):
        self._log(logging.DEBUG, event, **fields)

    def info(self, event, **fields):
        self._log(logging.INFO, event, **fields)

    def warning(self, event, **fields):
        self._log(logging.WARNING, event, **fields)

    def error(self, event, exc_info=None, **fields):
        self._log(logging.ERROR, event, exc_info=exc_info, **fields)

    def exception(self, event, **fields):
        """ERROR with the active exception's traceback attached."""
        self._log(logging.ERROR, event, exc_info=True, **fields)

    def log(self, level, event, **fields):
        self._log(level, event, **fields)


def get_logger(name):
    """Return the event logger for one layer, e.g. get_logger('api')."""
    return EventLogger(logging.getLogger(f"{ROOT_LOGGER}.{name}"))


# Silent until configure_logging() runs, so importing a module (tests, the CLI)
# never spams the console.
logging.getLogger(ROOT_LOGGER).addHandler(logging.NullHandler())

_CONFIGURED = False


def configure_logging(level=None, log_file=None, stream=True):
    """Attach the JSON handlers to the 'resolution' logger. Safe to call twice.

    level    : overrides LOG_LEVEL
    log_file : overrides LOG_FILE ("" / "off" disables the file sink)
    stream   : also write to stdout (the server: yes; the interactive CLI: no)
    """
    global _CONFIGURED
    if _CONFIGURED:
        return
    _CONFIGURED = True

    root = logging.getLogger(ROOT_LOGGER)
    root.setLevel((level or os.environ.get("LOG_LEVEL", "INFO")).upper())
    root.propagate = False  # don't double-print through Python's root logger

    formatter = JsonFormatter()
    ctx_filter = _ContextFilter()

    if stream:
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(formatter)
        h.addFilter(ctx_filter)
        root.addHandler(h)

    path = log_file if log_file is not None else os.environ.get("LOG_FILE", "logs/app.log")
    if path and path.lower() not in ("off", "none", "disabled"):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        fh = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(formatter)
        fh.addFilter(ctx_filter)
        root.addHandler(fh)
