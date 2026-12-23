"""Conditional requests on projects: ETags from ``Project.version``.

* ``If-Match`` on ``PATCH``, ``PUT`` and ``DELETE``: the write happens only if
  the project is still at that version, else 412 with the current project, so
  a client can't overwrite a change it hasn't seen ("lost update"). Without the
  header, writes go through as before.
* ``If-None-Match`` on ``GET``: 304 when the client's copy is current.

The tags are strong (``"7"``); ``If-Match`` uses strong comparison, so a weak
tag (``W/"7"``) never matches, as RFC 9110 says.
"""

from __future__ import annotations

from rest_framework import status
from rest_framework.exceptions import APIException


def etag(project) -> str:
    return f'"{project.version}"'


def _tags(header: str) -> list[str]:
    return [tag.strip() for tag in header.split(",") if tag.strip()]


class PreconditionFailed(APIException):
    status_code = status.HTTP_412_PRECONDITION_FAILED
    default_code = "stale"

    def __init__(self, current: dict):
        super().__init__()
        # Set directly, so the current project stays an object and isn't stringified.
        self.detail = {
            "detail": "Someone changed this project since you loaded it. "
            "Reload it, then make your change again.",
            "code": "stale",
            "current": current,
        }


def check_if_match(request, project, current) -> None:
    """Raise 412 unless ``If-Match`` is absent, ``*``, or names this version.
    ``current`` is a callable giving the project as the API shows it."""
    header = request.headers.get("If-Match")
    if header is None:
        return
    tags = _tags(header)
    if "*" in tags or etag(project) in tags:
        return
    raise PreconditionFailed(current())


def not_modified(request, project) -> bool:
    """``If-None-Match`` names this version (weak comparison, as for GET)."""
    header = request.headers.get("If-None-Match")
    if header is None:
        return False
    tags = [tag.removeprefix("W/") for tag in _tags(header)]
    return "*" in tags or etag(project) in tags
