"""What changed in a project, for the activity log and the project's history."""

from __future__ import annotations

from audit.log import Action, record

# The fields people edit; each change is logged as [before, after].
TRACKED = ("name", "description", "status", "due_on")
# Long descriptions are cut in the log; the project itself keeps them whole.
MAX_TEXT = 200


def _value(project, field):
    value = getattr(project, field)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return value[:MAX_TEXT] + "…"
    return value


def snapshot(project) -> dict:
    return {field: _value(project, field) for field in TRACKED}


def log_changes(project, before: dict, *, actor, bulk: bool = False) -> None:
    """One ``project.updated`` event naming what changed; nothing if nothing did."""
    after = snapshot(project)
    changes = {f: [before[f], after[f]] for f in TRACKED if before[f] != after[f]}
    if not changes:
        return
    data = {"changes": changes}
    if bulk:
        data["bulk"] = True
    record(project.tenant, Action.PROJECT_UPDATED, actor=actor, target=project, data=data)
