"""URL configuration for the accounts application.

Handles login, logout, password reset, the vendor dashboard, and the
permission-management screen for a single User.
"""

from django.contrib.auth import views as auth_views
from django.urls import path

from apps.accounts import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.LoginView.as_view(), name="login"),
    path("cerrar-sesion/", views.LogoutView.as_view(), name="logout"),
    path("panel/", views.DashboardView.as_view(), name="dashboard"),
    path(
        "usuarios/<uuid:pk>/permisos/",
        views.UserPermissionsView.as_view(),
        name="user_permissions",
    ),
    # Password reset
    path(
        "restablecer-contrasena/",
        views.PasswordResetView.as_view(),
        name="password_reset",
    ),
    path(
        "restablecer-contrasena/enviado/",
        auth_views.PasswordResetDoneView.as_view(
            template_name="accounts/password_reset_done.html"
        ),
        name="password_reset_done",
    ),
    path(
        "restablecer-contrasena/<str:uidb64>/<str:token>/",
        views.PasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    path(
        "restablecer-contrasena/completado/",
        auth_views.PasswordResetCompleteView.as_view(
            template_name="accounts/password_reset_complete.html"
        ),
        name="password_reset_complete",
    ),
]
