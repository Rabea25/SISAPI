"""
Structured logging.

Django's default logging is human-prose to a console: fine when you are
watching one process, useless the moment there are forty gunicorn workers
interleaving lines and you want "everything that happened during the request
that returned 500". Two things fix that -- one line per event as JSON so a log
store can index the fields, and an id that ties every line from one request
together.

The request id is taken from an inbound `X-Request-ID` when there is one, so a
trace started at the load balancer survives into these logs instead of
restarting at the application boundary. It is echoed back on the response, so
a caller who reports a failure can quote the id.
"""

import json
import logging
import time
import uuid
from contextvars import ContextVar

# A ContextVar rather than thread-local storage: it is correct under sync
# workers and under async ones, where a thread may serve several requests.
_request_id: ContextVar[str] = ContextVar("request_id", default="-")


def get_request_id():
    return _request_id.get()


class RequestIdFilter(logging.Filter):
    """Attaches the current request id to every record, including Django's own."""

    def filter(self, record):
        record.request_id = get_request_id()
        return True


# Everything LogRecord carries out of the box. Anything else on the record came
# from an `extra=` and is worth emitting.
_STANDARD_FIELDS = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__
) | {"asctime", "message", "taskName", "request_id"}


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "timestamp": time.strftime(
                "%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)
            )
            + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "requestId": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        for key, value in record.__dict__.items():
            if key not in _STANDARD_FIELDS:
                payload[key] = value

        # default=str so an unexpected object in `extra` degrades to its repr
        # rather than taking down the logging call that was reporting a problem.
        return json.dumps(payload, default=str)


class RequestLogMiddleware:
    """
    One structured line per request, and an id tying it to everything else the
    request logged.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self.logger = logging.getLogger("sisapi.request")

    def __call__(self, request):
        incoming = request.headers.get("X-Request-ID", "")
        # Bounded and sanitised: this value reaches log lines and a response
        # header, and it arrives from the network.
        request_id = (
            incoming[:64]
            if incoming and incoming.replace("-", "").replace("_", "").isalnum()
            else uuid.uuid4().hex
        )
        token = _request_id.set(request_id)
        request.request_id = request_id

        started = time.perf_counter()
        try:
            response = self.get_response(request)
        except Exception:
            self.logger.exception(
                "request failed",
                extra={
                    "method": request.method,
                    "path": request.path,
                    "durationMs": round((time.perf_counter() - started) * 1000, 2),
                },
            )
            _request_id.reset(token)
            raise

        duration = round((time.perf_counter() - started) * 1000, 2)
        user = getattr(request, "user", None)
        self.logger.info(
            "request",
            extra={
                "method": request.method,
                "path": request.path,
                "status": response.status_code,
                "durationMs": duration,
                # The account, not the person: usernames are ids here, and the
                # profile id is what a support question will be about.
                "user": getattr(user, "username", None) if getattr(user, "is_authenticated", False) else None,
            },
        )
        response["X-Request-ID"] = request_id
        _request_id.reset(token)
        return response
