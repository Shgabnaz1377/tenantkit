"""Ending a user's sessions on every device."""

from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from .models import SessionCutoff


def end_all_sessions(user_id) -> int:
    """Refuse every refresh token the user holds; returns how many were blacklisted.

    The cutoff covers every refresh token, even ones with no blacklist row;
    blacklisting the known ones as well keeps the token tables truthful.
    """
    with transaction.atomic():
        SessionCutoff.objects.update_or_create(
            user_id=user_id, defaults={"not_before": timezone.now()}
        )
        outstanding = OutstandingToken.objects.filter(
            user_id=user_id, blacklistedtoken__isnull=True
        )
        revoked = [BlacklistedToken(token=token) for token in outstanding]
        BlacklistedToken.objects.bulk_create(revoked, ignore_conflicts=True)
    return len(revoked)
