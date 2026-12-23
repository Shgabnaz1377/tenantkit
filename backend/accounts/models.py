from django.conf import settings
from django.db import models


class SessionCutoff(models.Model):
    """Refresh tokens issued before ``not_before`` are refused ("sign out everywhere").

    The token blacklist only knows tokens it has a row for. This cutoff also
    covers tokens minted before the blacklist existed, or whose rows were lost,
    because it is checked against the token's own ``iat`` claim.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="session_cutoff",
    )
    not_before = models.DateTimeField()

    def __str__(self) -> str:
        return f"{self.user} sessions before {self.not_before:%Y-%m-%d %H:%M:%S}"


class VerifiedEmail(models.Model):
    """The address a user has proved they can read mail at.

    Kept apart from ``User.email`` so the standard user model stays as it is.
    It records which address was verified: if ``User.email`` changes, the user
    is unverified again until they confirm the new one. Anything that trusts
    an email address (invitations by email) must use this, never ``User.email``.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="verified_email",
    )
    email = models.EmailField()
    verified_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.user} verified {self.email}"
