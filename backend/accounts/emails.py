"""Email verification and password reset.

Both send a link to the address on the account; the link goes to the SPA at
``APP_URL``, which posts the token back to the API.

* **Verification** tokens are signed (``django.core.signing``) over the user
  id and the address, and expire after ``EMAIL_VERIFICATION_MAX_AGE``. A token
  for an old address is useless once the address changes.
* **Password reset** uses Django's own token generator: it is tied to the
  current password hash and last login, so a used link or one from before a
  password change no longer works, and it expires after
  ``PASSWORD_RESET_TIMEOUT``. A reset also signs the user out everywhere, and
  marks the address verified (the link was read there).

Requests answer the same whether or not an account matches, and the mail is
sent by a Celery task, so neither the response nor its timing says whether an
account exists.
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework.exceptions import ValidationError

from .models import VerifiedEmail
from .sessions import end_all_sessions

VERIFY_SALT = "tenantkit.accounts.verify-email"
BAD_LINK = "This link is invalid or has expired. Ask for a new one."


def app_link(path: str, **params) -> str:
    return f"{settings.APP_URL.rstrip('/')}{path}?{urlencode(params)}"


def send_template_mail(to: str, template: str, context: dict) -> None:
    context = {"app_url": settings.APP_URL, **context}
    subject = render_to_string(f"accounts/email/{template}_subject.txt", context).strip()
    body = render_to_string(f"accounts/email/{template}.txt", context)
    send_mail(subject, body, None, [to])


# --- Verification -------------------------------------------------------------


def is_verified(user) -> bool:
    if not user.email:
        return False
    return VerifiedEmail.objects.filter(user=user, email__iexact=user.email).exists()


def verification_token(user) -> str:
    return signing.dumps({"u": user.pk, "e": user.email.lower()}, salt=VERIFY_SALT)


def send_verification(user) -> bool:
    """Queue a verification mail after the current transaction commits."""
    if not user.email or is_verified(user):
        return False
    from .tasks import send_verification_email

    transaction.on_commit(lambda: send_verification_email.delay(user.pk))
    return True


def mark_verified(user) -> None:
    VerifiedEmail.objects.update_or_create(user=user, defaults={"email": user.email.lower()})


def verify(token: str):
    """Mark the address in ``token`` verified; returns the user."""
    try:
        data = signing.loads(token, salt=VERIFY_SALT, max_age=settings.EMAIL_VERIFICATION_MAX_AGE)
    except signing.BadSignature as exc:  # Includes SignatureExpired.
        raise ValidationError({"token": [BAD_LINK]}) from exc
    user = get_user_model().objects.filter(pk=data.get("u"), is_active=True).first()
    if user is None or user.email.lower() != data.get("e"):
        raise ValidationError({"token": [BAD_LINK]})
    mark_verified(user)
    return user


# --- Password reset -------------------------------------------------------------


def find_account(identifier: str):
    """The active account ``identifier`` names, or None.

    Same rule as invitations: with ``@`` it is an email address and must match
    exactly one account; otherwise it is a username.
    """
    identifier = identifier.strip()
    users = get_user_model().objects.filter(is_active=True)
    if "@" in identifier:
        matches = list(users.filter(email__iexact=identifier)[:2])
        return matches[0] if len(matches) == 1 else None
    return users.filter(username__iexact=identifier).first()


def request_password_reset(identifier: str) -> None:
    user = find_account(identifier)
    if user is None or not user.email or not user.has_usable_password():
        return
    from .tasks import send_password_reset_email

    transaction.on_commit(lambda: send_password_reset_email.delay(user.pk))


def password_reset_link(user) -> str:
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    return app_link("/reset-password", uid=uid, token=default_token_generator.make_token(user))


def reset_password(uid: str, token: str, password: str):
    try:
        pk = force_str(urlsafe_base64_decode(uid))
        user = get_user_model().objects.filter(pk=pk, is_active=True).first()
    except (ValueError, TypeError, OverflowError):
        user = None
    if user is None or not default_token_generator.check_token(user, token):
        raise ValidationError({"token": [BAD_LINK]})
    try:
        password_validation.validate_password(password, user)
    except DjangoValidationError as exc:
        raise ValidationError({"password": list(exc.messages)}) from exc
    with transaction.atomic():
        user.set_password(password)
        user.save(update_fields=["password"])
        if user.email:
            mark_verified(user)  # The link was read at this address.
        end_all_sessions(user.pk)
    return user
