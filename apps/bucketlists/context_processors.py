"""What the site shell needs to know about a visitor's list (the header count, "On your list")."""

from django.urls import reverse
from django.utils.functional import cached_property

from . import shortlist


class _VisitorList:
    """Read only when a template asks, and without queries."""

    def __init__(self, request):
        self.request = request

    @cached_property
    def _entries(self):
        return shortlist.entries(self.request)

    @property
    def count(self):
        return len(self._entries)

    @property
    def url(self):
        return reverse("bucketlists:shortlist")

    @cached_property
    def remove_urls(self):
        """An item is on the list when its remove address is in here (a template can test that)."""
        return {reverse("bucketlists:shortlist_remove", args=pair) for pair in self._entries}


def visitor_list(request):
    user = getattr(request, "user", None)
    if user is None or user.is_authenticated or not hasattr(request, "session"):
        return {}
    return {"your_list": _VisitorList(request)}
