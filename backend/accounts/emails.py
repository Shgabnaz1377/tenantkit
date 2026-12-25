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
* **Sign-in links** are signed over the user id and a stamp of the password
  hash, the last login and the address, and expire after
  ``SIGN_IN_LINK_TIMEOUT``. Signing in changes the last login, so a link works
  once. They go only to a confirmed address. Two-factor still asks for a code.

Requests answer the same whether or not an account matches. A reset request
always queues the same task, which looks the account up in the worker, so
neither the response nor its timing says whether an account exists.

Mail is queued after the transaction commits, and a failure to queue (broker
down) or to send is logged, never turned into an error for a change that has
already been saved. Each recipient gets at most one mail of a kind per
cooldown, so nobody can use these endpoints to flood someone's inbox (the
cooldown lives in the cache, which production shares via ``CACHE_URL``).
"""

from __future__ import annotations

import logging
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import EmailMessage
from django.db import transaction
from django.template.loader import render_to_string
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework.exceptions import AuthenticationFailed, ValidationError

from . import locks
from .models import VerifiedEmail, wants_mail
from .sessions import end_all_sessions

logger = logging.getLogger(__name__)

VERIFY_SALT = "tenantkit.accounts.verify-email"
BAD_LINK = "This link is invalid or has expired. Ask for a new one."
# Seconds before the same person can be sent the same kind of mail again.
MAIL_COOLDOWN = 60


def queue(task, *args) -> None:
    """Run ``task.delay(*args)`` once the current transaction commits.

    The change is already saved by then: if queueing (or, in eager mode,
    sending) fails, log it rather than answer 500 for a change that happened.
    """

    def send():
        try:
            task.delay(*args)
        except Exception:
            logger.exception("Could not queue %s%r", task.name, args)

    transaction.on_commit(send)


def first_in_cooldown(kind: str, key, seconds: int = MAIL_COOLDOWN) -> bool:
    """True the first time in ``seconds`` for this kind of mail and recipient."""
    return cache.add(f"mail_cooldown_{kind}_{key}", 1, seconds)


def release_cooldown(kind: str, key) -> None:
    """Give back what ``first_in_cooldown`` took: the mail didn't go, so the next
    try (a "Send again") must not wait out the cooldown for nothing."""
    cache.delete(f"mail_cooldown_{kind}_{key}")


def send_in_cooldown(kind: str, key, to: str, template: str, context: dict, **kwargs) -> None:
    """``send_template_mail``, giving the cooldown back if sending fails."""
    try:
        send_template_mail(to, template, context, **kwargs)
    except Exception:
        release_cooldown(kind, key)
        raise


def app_link(path: str, **params) -> str:
    return f"{settings.APP_URL.rstrip('/')}{path}?{urlencode(params)}"


def one_line(text: str) -> str:
    """``text`` with any line breaks and runs of spaces made single spaces: for a
    name that goes into a subject (a header can't hold a line break)."""
    return " ".join(text.split())


def send_template_mail(
    to: str, template: str, context: dict, *, headers: dict | None = None
) -> None:
    context = {"app_url": settings.APP_URL, **context}
    subject = render_to_string(f"accounts/email/{template}_subject.txt", context).strip()
    body = render_to_string(f"accounts/email/{template}.txt", context)
    EmailMessage(subject, body, None, [to], headers=headers).send()


# --- Unsubscribing from optional mails ---------------------------------------
#
# Each optional mail carries a link that turns that kind off without signing in,
# and List-Unsubscribe headers (RFC 2369, RFC 8058) so a mail app's own
# "Unsubscribe" button does the same with one POST. The link doesn't expire:
# an old mail should still work. It only ever turns a kind *off*.

UNSUBSCRIBE_SALT = "tenantkit.accounts.unsubscribe"
OPTIONAL_MAILS = ("mentions", "due_reminders")  # Fields of EmailPreferences.


def unsubscribe_token(user, kind: str) -> str:
    assert kind in OPTIONAL_MAILS, kind
    return signing.dumps({"u": user.pk, "k": kind}, salt=UNSUBSCRIBE_SALT)


def unsubscribe_context(user, kind: str) -> tuple[str, dict]:
    """The page link for the mail's text, and the headers for mail apps."""
    token = unsubscribe_token(user, kind)
    one_click = (
        f"{settings.API_URL.rstrip('/')}/api/auth/unsubscribe/?{urlencode({'token': token})}"
    )
    headers = {
        "List-Unsubscribe": f"<{one_click}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    return app_link("/unsubscribe", token=token), headers


def unsubscribe(token: str) -> str:
    """Turn off the kind of mail ``token`` names; returns that kind."""
    from .models import EmailPreferences

    try:
        data = signing.loads(token, salt=UNSUBSCRIBE_SALT)
    except signing.BadSignature:
        raise ValidationError({"token": "This unsubscribe link is not valid."}) from None
    kind = data.get("k")
    user = get_user_model().objects.filter(pk=data.get("u")).first()
    if user is None or kind not in OPTIONAL_MAILS:
        raise ValidationError({"token": "This unsubscribe link is not valid."})
    EmailPreferences.objects.update_or_create(user=user, defaults={kind: False})
    return kind


# --- Verification -------------------------------------------------------------


def is_verified(user) -> bool:
    if not user.email:
        return False
    return VerifiedEmail.objects.filter(user=user, email__iexact=user.email).exists()


def verification_token(user) -> str:
    return signing.dumps({"u": user.pk, "e": user.email.lower()}, salt=VERIFY_SALT)


def verification_status(user) -> bool | None:
    """True or False, or None for an account with no address (nothing to verify)."""
    return is_verified(user) if user.email else None


class Cooldown(Exception):
    """The same mail went to the same person less than ``MAIL_COOLDOWN`` ago."""


def send_verification(user) -> bool:
    """Queue a verification mail after the current transaction commits.

    False if there is nothing to verify; raises ``Cooldown`` if one was sent
    to this user less than a minute ago.
    """
    if not user.email or is_verified(user):
        return False
    if not first_in_cooldown("verify", user.pk):
        raise Cooldown
    from .tasks import send_verification_email

    queue(send_verification_email, user.pk)
    return True


def mark_verified(user) -> None:
    """Record ``user.email`` as confirmed, and hand them invitations waiting for it."""
    from tenancy.members import claim_invitations

    VerifiedEmail.objects.update_or_create(user=user, defaults={"email": user.email.lower()})
    claim_invitations(user)


def verify(token: str):
    """Mark the address in ``token`` verified; returns the user."""
    try:
        data = signing.loads(token, salt=VERIFY_SALT, max_age=settings.EMAIL_VERIFICATION_MAX_AGE)
    except signing.BadSignature as exc:  # Includes SignatureExpired.
        raise ValidationError({"token": [BAD_LINK]}) from exc
    with transaction.atomic():
        # Locked, as an address change is: one confirmed at the same time is seen
        # here (and spends this link) rather than overwritten with the old address.
        user = (
            get_user_model()
            .objects.select_for_update()
            .filter(pk=data.get("u"), is_active=True)
            .first()
        )
        if user is None or user.email.lower() != data.get("e"):
            raise ValidationError({"token": [BAD_LINK]})
        mark_verified(user)
    return user


# --- Password reset -------------------------------------------------------------


def encodable(value: str) -> bool:
    """Whether the database can take ``value`` (JSON may hold a lone surrogate, and
    PostgreSQL refuses NUL in text)."""
    if "\x00" in value:
        return False
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


def find_account(identifier: str):
    """The active account ``identifier`` names, or None.

    Same rule as invitations: with ``@`` it is an email address and must match
    exactly one account; otherwise it is a username.
    """
    identifier = identifier.strip()
    if not encodable(identifier):
        return None  # No account could be called that.
    users = get_user_model().objects.filter(is_active=True)
    if "@" in identifier:
        matches = list(users.filter(email__iexact=identifier)[:2])
        return matches[0] if len(matches) == 1 else None
    return by_username(users, identifier)


def by_username(users, name: str):
    """The account in ``users`` named ``name`` in any case, as signing in finds it.

    Accounts from before usernames were unique regardless of case may differ only
    in case: then only the exact name matches, never a guess between them. Folded
    as sign-up stored it first (NFKC).
    """
    if not encodable(name):
        return None  # No account could be called that.
    name = get_user_model().normalize_username(name)
    matches = list(users.filter(username__iexact=name)[:2])
    if len(matches) == 1:
        return matches[0]
    return users.filter(username=name).first() if matches else None


def request_password_reset(identifier: str) -> None:
    """Queue the lookup and the mail; the request itself does the same work either way."""
    from .tasks import send_password_reset_email

    queue(send_password_reset_email, identifier.strip()[:254])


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
        # Again, locked: an address change confirmed meanwhile moved the account
        # (and spent this link, whose token covers the address).
        user = (
            get_user_model().objects.select_for_update().filter(pk=user.pk, is_active=True).first()
        )
        if user is None or not default_token_generator.check_token(user, token):
            raise ValidationError({"token": [BAD_LINK]})
        user.set_password(password)
        user.save(update_fields=["password"])
        if user.email:
            mark_verified(user)  # The link was read at this address.
        end_all_sessions(user.pk)
        from .notices import notify

        notify(user, "password_reset")
    return user


# --- Signing in with an emailed link ------------------------------------------------

LINK_SALT = "tenantkit.accounts.sign-in-link"
BAD_SIGN_IN_LINK = "This sign-in link is invalid, used or expired. Ask for a new one."


def _sign_in_stamp(user) -> str:
    """Changes when the account signs in, or its password or address changes.

    Signing in updates ``last_login``, so a link works once: the sign-in it
    starts is what kills it. Links go only to a confirmed address: an address
    nobody confirmed (a typo at sign-up, someone else's) must not open the account.
    """
    value = f"{user.password}|{user.last_login}|{(user.email or '').lower()}"
    return salted_hmac(LINK_SALT, value, algorithm="sha256").hexdigest()[:20]


def request_sign_in_link(identifier: str, tenant: str | None = None) -> None:
    """Queue the lookup and the mail; same work, and same answer, either way."""
    from .tasks import send_sign_in_link_email

    queue(send_sign_in_link_email, identifier.strip()[:254], (tenant or "")[:63] or None)


def sign_in_link(user, tenant: str | None = None) -> str:
    payload = {"u": user.pk, "s": _sign_in_stamp(user)}
    if tenant:
        payload["t"] = tenant
    return app_link("/login", link=signing.dumps(payload, salt=LINK_SALT))


def read_sign_in_link(token: str):
    """The user a sign-in link is for and the tenant it asked for; else AuthenticationFailed.

    Call inside a transaction: the user row stays locked until it commits, so two
    requests with the same link can't both pass before the first changes last_login.
    """
    try:
        data = signing.loads(token, salt=LINK_SALT, max_age=settings.SIGN_IN_LINK_TIMEOUT)
    except signing.BadSignature as exc:
        raise AuthenticationFailed(BAD_SIGN_IN_LINK) from exc
    users = get_user_model().objects.select_for_update()
    user = users.filter(pk=data.get("u"), is_active=True).first()
    if user is None or not is_verified(user):
        raise AuthenticationFailed(BAD_SIGN_IN_LINK)
    if not constant_time_compare(_sign_in_stamp(user), str(data.get("s", ""))):
        raise AuthenticationFailed(BAD_SIGN_IN_LINK)
    return user, data.get("t")


# --- Changing the address ---------------------------------------------------------

CHANGE_SALT = "tenantkit.accounts.change-email"
CHANGE_MAX_AGE = 24 * 3600


def _password_stamp(user) -> str:
    """Changes whenever the password does: a pending address change dies with it."""
    return salted_hmac(CHANGE_SALT, user.password, algorithm="sha256").hexdigest()[:20]


def _address_taken(user, email: str) -> bool:
    return get_user_model().objects.filter(email__iexact=email).exclude(pk=user.pk).exists()


def request_email_change(user, new_email: str) -> None:
    """Send a confirmation link to ``new_email``; the address changes only when it is used.

    The current address (if any) is told first, so someone who learned the
    password can't quietly move the account to their own address; resetting
    or changing the password then kills the pending link.
    """
    new_email = new_email.strip().lower()
    if new_email == (user.email or "").lower():
        raise ValidationError({"email": ["That is already your address."]})
    if _address_taken(user, new_email):
        # Sign-up refuses a used address too, so this reveals nothing new.
        raise ValidationError({"email": ["Another account uses that address."]})
    if not first_in_cooldown("change", user.pk):
        raise Cooldown
    from .tasks import send_email_change_emails

    payload = {
        "u": user.pk,
        "from": (user.email or "").lower(),
        "to": new_email,
        "pw": _password_stamp(user),
    }
    token = signing.dumps(payload, salt=CHANGE_SALT)
    queue(send_email_change_emails, user.pk, new_email, token)


def confirm_email_change(token: str):
    """Switch the account to the confirmed new address; returns the user."""
    try:
        data = signing.loads(token, salt=CHANGE_SALT, max_age=CHANGE_MAX_AGE)
    except signing.BadSignature as exc:
        raise ValidationError({"token": [BAD_LINK]}) from exc
    with transaction.atomic():
        # Locked: a password reset (which kills pending links) or another link
        # for this account confirmed at the same time waits, and is seen below.
        user = (
            get_user_model()
            .objects.select_for_update()
            .filter(pk=data.get("u"), is_active=True)
            .first()
        )
        # Refuse if the address or the password changed since the link was sent.
        if (
            user is None
            or (user.email or "").lower() != data.get("from")
            or not constant_time_compare(_password_stamp(user), data.get("pw", ""))
        ):
            raise ValidationError({"token": [BAD_LINK]})
        # Checked under the address's lock: two confirmations of one address at
        # once must not both take it.
        locks.hold("email", data["to"])
        if _address_taken(user, data["to"]):
            raise ValidationError({"token": ["Another account now uses that address."]})
        user.email = data["to"]
        user.save(update_fields=["email"])
        mark_verified(user)  # The link was opened from the new inbox.
    return user


def export_section(sender, user, **kwargs):
    """``account_export`` receiver: which address is confirmed, and since when."""
    record = VerifiedEmail.objects.filter(user=user).first()
    return "email_verification", {
        "verified_email": record.email if record else None,
        "verified_at": record.verified_at.isoformat() if record else None,
        "current_email_verified": verification_status(user),
        "mail_on_mentions": wants_mail(user, "mentions"),
        "mail_on_due_reminders": wants_mail(user, "due_reminders"),
    }
