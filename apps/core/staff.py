"""The one staff gate (standards S8, decided by James 2026-12-06).

Staff are the members of the ``Staff`` group, which carries ``accounts.can_access_staff_dashboard``;
superusers pass too. ``User.can_access_staff`` answers the question, and every staff page is wrapped in
``staff_only``. Permissions are never given to individual users (AGENTS.md); accounts migration 0020 made
the group and moved everyone who had staff access into it.
"""

from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

STAFF_GROUP = "Staff"
STAFF_PERMISSION = "accounts.can_access_staff_dashboard"


def is_staff_member(user):
    """Signed in and allowed onto the staff pages."""
    return bool(user and user.is_authenticated and getattr(user, "can_access_staff", False))


def staff_only(view):
    """Staff page: visitors go to sign in, signed-in members who aren't staff get 403."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not is_staff_member(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    wrapped.is_staff_page = True  # found by apps.pages.tests.test_staff_pages
    return wrapped
