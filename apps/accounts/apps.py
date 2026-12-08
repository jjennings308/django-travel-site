from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "apps.accounts"
    label = "accounts"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in, user_login_failed

        from .signals import on_logged_in, on_login_failed

        user_logged_in.connect(on_logged_in, dispatch_uid="accounts_login_history_in")
        user_login_failed.connect(on_login_failed, dispatch_uid="accounts_login_history_failed")
