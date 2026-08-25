"""
Domain errors, and the single place they become HTTP responses.

Before this, every handler did some variation of:

    except Exception as e:
        return Response({"error": str(e)}, status=400)

which has three problems. It catches bugs as if they were user mistakes, so a
typo in the code reports itself as a bad request. It ships internal text --
including database errors, which quote SQL and column names -- to whoever
called the endpoint. And the response shape was whatever that particular
handler felt like: sometimes {"error": "..."}, sometimes {"detail": "..."},
sometimes {"failed": [...]}, so a client could not write one error path.

Here, code that rejects something raises a typed error describing *why*, and
this module is the only thing that knows what HTTP looks like. Anything that
is not a DomainError and not a DRF exception is a bug: it is deliberately
allowed to fall through to Django's 500, which says nothing.

Every error response, from any endpoint, has the same shape:

    {"error": {"code": "credit_limit",
               "message": "Credit limit exceeded: 24 hours registered...",
               "details": {...}}}          # details only when there is more to say

`code` is the stable, machine-readable part; `message` is for humans.
"""

from rest_framework.views import exception_handler as drf_exception_handler


class DomainError(Exception):
    """A rule said no. Not a bug -- an answer."""

    status_code = 400
    default_code = "invalid"
    default_message = "The request could not be completed."

    def __init__(self, message=None, code=None, **details):
        self.message = message or self.default_message
        self.code = code or self.default_code
        self.details = {k: v for k, v in details.items() if v is not None}
        super().__init__(self.message)

    def as_dict(self):
        body = {"code": self.code, "message": self.message}
        if self.details:
            body["details"] = self.details
        return {"error": body}


class ValidationFailed(DomainError):
    default_code = "validation_error"
    default_message = "The request was rejected."


class NotFound(DomainError):
    status_code = 404
    default_code = "not_found"
    default_message = "Not found."


class Conflict(DomainError):
    status_code = 409
    default_code = "conflict"
    default_message = "The request conflicts with the current state."


class NoCurrentTerm(Conflict):
    """
    Nothing academic can be answered without knowing which term it is.

    This used to surface as four different things across the API: a 200 with a
    null body, a 409 with {"error": ...}, a 409 with {"detail": ...}, and in
    one case a 500 from calling an attribute on None.
    """

    default_code = "no_current_term"
    default_message = "No current term is configured."


class RegistrationError(DomainError):
    """A registration was rejected for a stated business reason."""

    default_code = "registration_rejected"

    def __init__(self, message, registration_id=None, code=None):
        super().__init__(message, code=code, registrationId=registration_id)


class GradeEntryError(DomainError):
    """One grade update in a batch is invalid."""

    default_code = "grade_rejected"


class GradeBatchRejected(DomainError):
    """
    At least one update in a batch failed, so none of them were kept.

    The failures travel in `details.failed`. The old endpoint rolled the
    transaction back and then returned 200 listing the writes it had just
    discarded.
    """

    default_code = "batch_rejected"
    default_message = "No grades were saved; the batch was rejected."

    def __init__(self, failures):
        super().__init__(failed=failures)


# ---------------------------------------------------------------------------
# DRF integration
# ---------------------------------------------------------------------------

_GENERIC_MESSAGES = {
    400: "The request was rejected.",
    401: "Authentication credentials were not provided or are invalid.",
    403: "You do not have permission to perform this action.",
    404: "Not found.",
    405: "That method is not allowed on this endpoint.",
    406: "The requested representation is not available.",
    415: "Unsupported media type.",
    429: "Too many requests.",
}


def exception_handler(exc, context):
    """Wired up as REST_FRAMEWORK['EXCEPTION_HANDLER']."""
    if isinstance(exc, DomainError):
        from rest_framework.response import Response

        return Response(exc.as_dict(), status=exc.status_code)

    response = drf_exception_handler(exc, context)
    if response is None:
        # Not a DRF exception and not one of ours, so it is a bug. Returning
        # None hands it to Django, which renders an empty 500. That is the
        # correct amount to tell a client about a crash.
        return None

    detail = getattr(exc, "detail", None)
    code = getattr(detail, "code", None) or getattr(exc, "default_code", "error")

    if isinstance(detail, (dict, list)):
        # Serializer validation: the per-field errors are the useful part.
        if code == "invalid":
            code = "validation_error"
        body = {
            "code": code,
            "message": _GENERIC_MESSAGES.get(response.status_code, "The request failed."),
            "details": detail,
        }
    else:
        body = {
            "code": code,
            "message": str(detail) if detail else _GENERIC_MESSAGES.get(
                response.status_code, "The request failed."
            ),
        }

    response.data = {"error": body}
    return response
