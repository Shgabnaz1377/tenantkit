from django.urls import path

from .views import (
    ChangeEmailView,
    ChangePasswordView,
    ConfirmEmailChangeView,
    DeleteAccountView,
    ExportAccountView,
    LoginView,
    LogoutView,
    MeView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    RefreshView,
    ResendVerificationView,
    SignupView,
    VerifyEmailView,
)

urlpatterns = [
    path("login/", LoginView.as_view(), name="auth-login"),
    path("refresh/", RefreshView.as_view(), name="auth-refresh"),
    path("signup/", SignupView.as_view(), name="auth-signup"),
    path("logout/", LogoutView.as_view(), name="auth-logout"),
    path("me/", MeView.as_view(), name="auth-me"),
    path("password-reset/", PasswordResetRequestView.as_view(), name="auth-password-reset"),
    path(
        "password-reset/confirm/",
        PasswordResetConfirmView.as_view(),
        name="auth-password-reset-confirm",
    ),
    path("verify-email/", VerifyEmailView.as_view(), name="auth-verify-email"),
    path("verify-email/resend/", ResendVerificationView.as_view(), name="auth-verify-email-resend"),
    path("password/", ChangePasswordView.as_view(), name="account-password"),
    path("email/", ChangeEmailView.as_view(), name="account-email"),
    path("email/confirm/", ConfirmEmailChangeView.as_view(), name="account-email-confirm"),
    path("account/delete/", DeleteAccountView.as_view(), name="account-delete"),
    path("account/export/", ExportAccountView.as_view(), name="account-export"),
]
