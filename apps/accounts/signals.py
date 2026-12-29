"""Signals other apps listen to. accounts (layer 1) may not import notifications
(layer 2), so it announces events and notifications reacts."""

from django.dispatch import Signal

# Sent by RoleRequest.approve() / reject(); kwargs: request (the RoleRequest), approved (bool).
role_request_decided = Signal()

# Someone signed themselves up (args: request, user). Sent inside the sign-up transaction, before the
# account is verified; receivers must not raise or leave the transaction broken.
account_registered = Signal()


# Login history (decided by James 2026-12-07): the auth signals feed services.record_login. Connected in
# AccountsConfig.ready().


def on_logged_in(sender, request, user, **kwargs):
    from .services import record_login

    record_login(request, user, succeeded=True)


def on_login_failed(sender, credentials, request=None, **kwargs):
    from .models import LoginEvent
    from .services import account_for_failed_login, record_login

    try:
        user = account_for_failed_login(credentials)
    except Exception:  # never let the history get in the way of the login page
        return
    if user is not None:
        reason = LoginEvent.Reason.WRONG_PASSWORD if user.is_active else LoginEvent.Reason.INACTIVE
        record_login(request, user, succeeded=False, reason=reason)
