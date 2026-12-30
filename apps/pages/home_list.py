"""The items staff have picked for the list on the signed-out home page (docs/plans/homepage-upgrade.md H2):
approved, featured and given a featured order above 0, highest first. Featured alone is not a pick, because
the park and stadium importers set that flag."""

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.activities.models import Activity
from apps.approval_system.models import ApprovalStatus
from apps.events.models import Event
from apps.locations.models import POI, City

MOST = 6
# Fewer than this looks like a mistake rather than a list, so the page shows only the browse links.
FEWEST = 3


def picks():
    """Up to ``MOST`` picks as dicts, or nothing if there are fewer than ``FEWEST``."""
    today = timezone.localdate()
    approved = {"approval_status": ApprovalStatus.APPROVED}
    sources = (
        ("activity", Activity.get_public_activities().select_related("city__country", "region", "country")),
        ("city", City.objects.filter(**approved).select_related("country")),
        ("poi", POI.objects.filter(**approved).select_related("city__country")),
        (
            "event",
            Event.objects.filter(**approved)
            .filter(Q(end_date__gte=today) | Q(end_date=None, start_date__gte=today))
            .exclude(status="cancelled")
            .select_related("city__country", "country"),
        ),
    )
    found = []
    for kind, queryset in sources:
        chosen = queryset.filter(is_featured=True, featured_order__gt=0).order_by("-featured_order", "name")
        found += [(kind, item) for item in chosen[:MOST]]
    if len(found) < FEWEST:
        return []
    found.sort(key=lambda pick: (-pick[1].featured_order, pick[1].name))
    return [
        {
            "kind": kind,
            "pk": item.pk,
            "key": f"{kind}-{item.pk}",
            "name": item.name,
            "where": _where(kind, item),
            "add_url": reverse("bucketlists:shortlist_add", args=[kind, item.pk]),
            "remove_url": reverse("bucketlists:shortlist_remove", args=[kind, item.pk]),
        }
        for kind, item in found[:MOST]
    ]


def _where(kind, item):
    if kind == "city":
        return item.country.name
    if item.city:
        return f"{item.city.name}, {item.city.country.name}"
    if kind == "poi":
        return ""
    region = getattr(item, "region", None)
    wider = ", ".join(place.name for place in (region, item.country) if place)
    return wider or getattr(item, "location_text", "")
