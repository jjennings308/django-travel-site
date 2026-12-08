"""Multi-step account actions (AGENTS.md "Where code goes").

Changing your email (decided by James 2026-12-06): ``request_email_change`` mails a signed link to the new address;
``confirm_email_change`` switches the account over when it is opened and tells the old address. The link carries the
account, the old and the new address, signed and valid for ``EMAIL_CHANGE_DAYS``. It works once: after the change the
account's email no longer equals the old address in the link. No table is needed. Staff can still change an address
in the admin for someone who can't get in at all.
"""

import logging
from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

logger = logging.getLogger(__name__)

EMAIL_CHANGE_SALT = "accounts.change_email"
EMAIL_CHANGE_DAYS = 3
PLACEHOLDER_DOMAIN = "@noemail.invalid"  # placeholder addresses get no mail (as notify() does)


def mask_email(email):
    """n…@example.com: enough to recognise, not enough to copy from a forwarded notice."""
    local, _, domain = email.partition("@")
    return f"{local[:1]}…@{domain}" if domain else "…"


def email_change_token(user, new_email):
    return signing.dumps({"user": user.pk, "old": user.email, "new": new_email}, salt=EMAIL_CHANGE_SALT)


def request_email_change(request, user, new_email):
    """Mail the confirmation link to the new address. The account doesn't change yet."""
    link = request.build_absolute_uri(
        reverse("change_email_confirm", kwargs={"token": email_change_token(user, new_email)})
    )
    context = {
        "user": user,
        "link": link,
        "new_email": new_email,
        "days": EMAIL_CHANGE_DAYS,
        "site": settings.SITE_NAME,
    }
    send_mail(
        f"Confirm your new email for {settings.SITE_NAME}",
        render_to_string("accounts/emails/change_email_confirm.txt", context),
        settings.DEFAULT_FROM_EMAIL,
        [new_email],
        html_message=render_to_string("accounts/emails/change_email_confirm.html", context),
    )


@dataclass
class EmailChange:
    user: object = None
    problem: str = ""  # "invalid", "expired", "used" or "taken" when it didn't change


def confirm_email_change(token):
    """Switch the account to the new address and tell the old one. Returns an ``EmailChange``."""
    try:
        data = signing.loads(token, salt=EMAIL_CHANGE_SALT, max_age=EMAIL_CHANGE_DAYS * 24 * 3600)
    except signing.SignatureExpired:
        return EmailChange(problem="expired")
    except signing.BadSignature:
        return EmailChange(problem="invalid")
    users = get_user_model().objects
    user = users.filter(pk=data.get("user"), is_active=True).first()
    if user is None:
        return EmailChange(problem="invalid")
    if (user.email or "").lower() != (data.get("old") or "").lower():
        return EmailChange(user=user, problem="used")  # already changed (this link or another)
    new_email = data["new"]
    if users.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
        return EmailChange(user=user, problem="taken")
    old_email = user.email
    user.email = new_email
    user.save(update_fields=["email"])
    _tell_old_address(user, old_email, new_email)
    return EmailChange(user=user)


def _contact_email():
    """The site's contact address, unless it is still a "[placeholder]" (settings.LEGAL)."""
    address = getattr(settings, "LEGAL", {}).get("contact_email", "")
    return "" if not address or address.startswith("[") else address


def _tell_old_address(user, old_email, new_email):
    """A heads-up to the address the account had, in case the change wasn't theirs. Never raises: the change stands."""
    if not old_email or old_email.endswith(PLACEHOLDER_DOMAIN):
        return
    context = {
        "user": user,
        "masked": mask_email(new_email),
        "when": timezone.localtime(),
        "site": settings.SITE_NAME,
        "contact": _contact_email(),
    }
    try:
        send_mail(
            f"Your {settings.SITE_NAME} email address was changed",
            render_to_string("accounts/emails/change_email_notice.txt", context),
            settings.DEFAULT_FROM_EMAIL,
            [old_email],
        )
    except Exception:  # mail errors are logged, never raised (as notify() does)
        logger.exception("Could not send the email-change notice for user %s", user.pk)


# Login history (decided by James 2026-12-07): every sign-in, and every failed attempt on a real account, with time,
# IP address and browser; kept LOGIN_HISTORY_DAYS, then pruned nightly. Recording never stops a sign-in.

LOGIN_HISTORY_DAYS = 90
USER_AGENT_LENGTH = 300


def record_login(request, user, succeeded, reason=""):
    """Store one ``LoginEvent``. Never raises: a failure is logged without the request's data."""
    from ipaddress import ip_address

    from apps.core.ratelimit import client_ip

    from .models import LoginEvent

    try:
        ip = client_ip(request) if request is not None else ""
        try:
            ip = str(ip_address(ip))
        except ValueError:
            ip = None  # "unknown", or a header that isn't an address
        agent = (request.META.get("HTTP_USER_AGENT", "") if request is not None else "")[:USER_AGENT_LENGTH]
        LoginEvent.objects.create(user=user, succeeded=succeeded, reason=reason, ip=ip, user_agent=agent)
    except Exception:
        logger.exception("Could not record a %s login for user %s", "successful" if succeeded else "failed", user.pk)


def account_for_failed_login(credentials):
    """The account a failed sign-in was aimed at, looked up as ``EmailOrUsernameBackend`` does (username or email, any
    case), or None. Only the typed name is read, never the password; an unknown name gives None (nothing is stored)."""
    from django.db.models import Q

    name = (credentials or {}).get("username") or ""
    if not name:
        return None
    matches = list(get_user_model().objects.filter(Q(username__iexact=name) | Q(email__iexact=name))[:2])
    return matches[0] if len(matches) == 1 else None


def prune_login_history(days=LOGIN_HISTORY_DAYS, dry_run=False):
    """Delete sign-in records older than ``days``; returns how many (would have) gone."""
    from datetime import timedelta

    from .models import LoginEvent

    old = LoginEvent.objects.filter(at__lt=timezone.now() - timedelta(days=days))
    if dry_run:
        return old.count()
    return old.delete()[0]
