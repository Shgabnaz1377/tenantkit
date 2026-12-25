from django.apps import AppConfig


class TenancyConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tenancy"

    def ready(self) -> None:
        from django.contrib.auth import get_user_model
        from django.db.models.signals import post_save, pre_delete, pre_save

        from . import checks  # noqa: F401  (registers the system checks)

        user_model = get_user_model()
        pre_save.connect(_note_active, sender=user_model, dispatch_uid="tenancy.note_active")
        post_save.connect(
            _withdraw_if_deactivated, sender=user_model, dispatch_uid="tenancy.deactivated"
        )
        pre_delete.connect(_withdraw_on_delete, sender=user_model, dispatch_uid="tenancy.deleted")


def _note_active(sender, instance, update_fields=None, **kwargs):
    """Whether the account was active before this save (only when it might change)."""
    if instance.pk is None or (update_fields is not None and "is_active" not in update_fields):
        instance._tenancy_was_active = None
        return
    instance._tenancy_was_active = (
        sender.objects.filter(pk=instance.pk).values_list("is_active", flat=True).first()
    )


def _withdraw_if_deactivated(sender, instance, created=False, **kwargs):
    if not created and getattr(instance, "_tenancy_was_active", None) and not instance.is_active:
        from .members import withdraw_sent_by

        withdraw_sent_by(instance, inviter_deactivated=True)


def _withdraw_on_delete(sender, instance, **kwargs):
    """Deleted another way than delete_account (Django admin, say), which logs its
    own withdrawals first. Before the delete: it would clear ``invited_by``."""
    from .members import withdraw_sent_by

    withdraw_sent_by(instance, account_deleted=True)
