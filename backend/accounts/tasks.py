from celery import shared_task
from django.core.management import call_command


@shared_task
def flush_expired_tokens() -> None:
    """Periodic (Celery beat): drop expired rows from the token blacklist tables."""
    call_command("flushexpiredtokens")


def _active_user(user_id):
    from django.contrib.auth import get_user_model

    return get_user_model().objects.filter(pk=user_id, is_active=True).first()


@shared_task
def send_verification_email(user_id: int) -> bool:
    from .emails import app_link, is_verified, send_template_mail, verification_token

    user = _active_user(user_id)
    if user is None or not user.email or is_verified(user):
        return False
    link = app_link("/verify-email", token=verification_token(user))
    send_template_mail(user.email, "verify", {"user": user, "link": link})
    return True


@shared_task
def send_sign_in_link_email(identifier: str, tenant: str | None = None) -> bool:
    """Look the account up here, in the worker, so the request's timing reveals nothing."""
    from django.conf import settings

    from .emails import (
        find_account,
        first_in_cooldown,
        is_verified,
        send_in_cooldown,
        sign_in_link,
    )

    user = find_account(identifier)
    if user is None or not is_verified(user):
        return False  # No account, or no confirmed address to trust with a sign-in.
    if not first_in_cooldown("sign-in-link", user.pk):
        return False
    context = {
        "user": user,
        "link": sign_in_link(user, tenant),
        "minutes": settings.SIGN_IN_LINK_TIMEOUT // 60,
    }
    send_in_cooldown("sign-in-link", user.pk, user.email, "sign_in_link", context)
    return True


@shared_task
def send_password_reset_email(identifier: str) -> bool:
    """Look the account up here, in the worker, so the request's timing reveals nothing."""
    from django.conf import settings

    from .emails import (
        find_account,
        first_in_cooldown,
        is_verified,
        password_reset_link,
        send_in_cooldown,
    )

    user = find_account(identifier)
    if user is None or not user.has_usable_password():
        return False
    # Only to a confirmed address, as for sign-in links: an address typed wrong
    # at sign-up and never confirmed belongs to someone else, and the link
    # would open the account to them.
    if not is_verified(user):
        return False
    if not first_in_cooldown("reset", user.pk):
        return False
    context = {
        "user": user,
        "link": password_reset_link(user),
        "minutes": settings.PASSWORD_RESET_TIMEOUT // 60,
    }
    send_in_cooldown("reset", user.pk, user.email, "password_reset", context)
    return True


@shared_task
def send_email_change_emails(user_id: int, new_email: str, token: str) -> bool:
    """Confirmation link to the new address, and a notice to the old one."""
    from .emails import app_link, send_template_mail

    user = _active_user(user_id)
    if user is None:
        return False
    context = {"user": user, "new_email": new_email}
    # The notice to the current address goes first: if it can't be sent, this
    # raises and the link is never sent either.
    if user.email:
        send_template_mail(user.email, "email_change_notice", context)
    link = app_link("/confirm-email-change", token=token)
    send_template_mail(new_email, "email_change", {**context, "link": link})
    return True


@shared_task
def send_security_notice(user_id: int, kind: str, details: dict) -> bool:
    from .emails import is_verified, send_template_mail
    from .notices import KINDS

    user = _active_user(user_id)
    # Checked again here: the address may have changed since the notice was queued.
    if user is None or not user.email or not is_verified(user):
        return False
    subject, message = KINDS[kind]
    context = {
        "user": user,
        "subject": subject,
        "message": message,
        **details,
    }
    send_template_mail(user.email, "security_notice", context)
    return True
