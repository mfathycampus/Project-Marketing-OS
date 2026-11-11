"""Errors you hear about, and logs you can follow.

- Every log record at ERROR level that carries an exception (all the `log.exception(...)` calls in the workers,
  and unhandled errors in the web app) is grouped into an `error_events` row: same place + exception type +
  line = one row whose count grows. The status page lists them; Telegram gets one notice per error per hour.
- Each web request gets an id (X-Request-ID header, and in every log line of that request), so a user's
  "it failed" can be matched to the exact log lines.
"""
import contextvars
import hashlib
import logging
import re
import traceback
import uuid
from datetime import datetime, timedelta, timezone

request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")
NOTIFY_EVERY = timedelta(hours=1)
_guard = contextvars.ContextVar("recording_error", default=False)


_ID = re.compile(r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}")


def route_of(path: str) -> str:
    """/api/v1/content-items/<uuid>/design/image -> /api/v1/content-items/{id}/design/image: the same failure on
    twenty posts is one error (one notice), not twenty."""
    return _ID.sub("{id}", path)


def fingerprint(source: str, exc: BaseException | None, message: str) -> str:
    where = ""
    if exc is not None and exc.__traceback__ is not None:
        last = traceback.extract_tb(exc.__traceback__)[-1]
        where = f"{last.filename.rsplit('/', 1)[-1]}:{last.lineno}"
        kind = type(exc).__name__
    else:
        kind = message[:80]
    return hashlib.sha1(f"{source}|{kind}|{where}".encode()).hexdigest()


def record(source: str, message: str, exc: BaseException | None = None, detail: str = "") -> None:
    """Store (or count) an error and notify at most once an hour per kind. Never raises."""
    if _guard.get():
        return
    token = _guard.set(True)
    try:
        from app import db, notify
        from app.models import ErrorEvent

        fp = fingerprint(source, exc, message)
        now = datetime.now(timezone.utc)
        if exc is not None and not detail:
            detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-6000:]
        send = False
        with db.SessionLocal() as s:
            row = s.query(ErrorEvent).filter(ErrorEvent.fingerprint == fp).one_or_none()
            if row is None:
                row = ErrorEvent(fingerprint=fp, source=source[:120], message=message[:2000], detail=detail,
                                 count=1, first_at=now, last_at=now, request_id=request_id.get())
                s.add(row)
            else:
                row.count += 1
                row.last_at, row.message, row.request_id = now, message[:2000], request_id.get()
                if detail:
                    row.detail = detail
            last = row.notified_at if row.notified_at is None or row.notified_at.tzinfo else \
                row.notified_at.replace(tzinfo=timezone.utc)
            if last is None or now - last >= NOTIFY_EVERY:
                row.notified_at, send = now, True
            count = row.count
            s.commit()
        if send:
            notify.send(f"⚠️ خطأ في النظام ({source}) تكرر {count} مرة:\n{message[:300]}", link="/ui/#/system")
    except Exception:  # noqa: BLE001 - reporting an error must never cause another
        pass
    finally:
        _guard.reset(token)


class ErrorRecorder(logging.Handler):
    """Logging handler: ERROR records with an exception become error events."""

    def __init__(self):
        super().__init__(level=logging.ERROR)

    def emit(self, rec: logging.LogRecord) -> None:
        if rec.name.startswith(("sqlalchemy", "app.observability")):
            return
        exc = rec.exc_info[1] if rec.exc_info else None
        if exc is None and rec.levelno < logging.CRITICAL:
            return  # plain error lines without an exception are already readable in the log
        try:
            message = rec.getMessage()
        except Exception:  # noqa: BLE001
            message = str(rec.msg)
        if exc is not None:
            message = f"{message}: {type(exc).__name__}: {exc}"
        source = rec.name if rec.name not in ("uvicorn.error", "root") else "web"
        record(source, message, exc)


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id.get() or "-"
        return True


LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"
_installed = False


def install(level: int = logging.INFO) -> None:
    """Once per process: record errors, and put the request id in every log line."""
    global _installed
    if _installed:
        return
    _installed = True
    root = logging.getLogger()
    root.addHandler(ErrorRecorder())
    flt = RequestIdFilter()
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, ErrorRecorder) for h in root.handlers):
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter(LOG_FORMAT))
        root.addHandler(h)
        if root.level == logging.WARNING or root.level == logging.NOTSET:
            root.setLevel(level)
    for h in root.handlers:
        h.addFilter(flt)
    # uvicorn's own loggers do not propagate to root: catch their unhandled-error records too
    for name in ("uvicorn.error",):
        logging.getLogger(name).addHandler(ErrorRecorder())


async def request_id_middleware(request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    token = request_id.set(rid[:40])
    try:
        response = await call_next(request)
    except Exception as exc:  # unhandled: record it and answer in Arabic with the id to quote
        from starlette.concurrency import run_in_threadpool  # a DB write and a Telegram call: off the event loop

        await run_in_threadpool(record, f"web {request.method} {route_of(request.url.path)}"[:120],
                                f"{type(exc).__name__}: {exc}", exc)
        from starlette.responses import JSONResponse
        response = JSONResponse({"detail": f"حدث خطأ غير متوقع في الخادم (الرمز {rid}). سُجّل الخطأ وأُبلغ المدير."},
                                status_code=500)
    finally:
        request_id.reset(token)
    response.headers["X-Request-ID"] = rid
    return response
