"""Signals sent by the audit app."""

from django.dispatch import Signal

# Sent with ``event`` (an AuditEvent) right after it is stored, inside the
# caller's transaction. Receivers that do slow work should defer it with
# ``transaction.on_commit``. The webhooks app sends events out from here.
event_recorded = Signal()
