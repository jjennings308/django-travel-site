"""Adding a catalogue item to a member's list, shared by the views and the visitor's list."""

from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404

from apps.activities.models import Activity
from apps.approval_system.models import ApprovalStatus
from apps.events.models import Event
from apps.locations.models import POI, City

from .models import BucketListItem

# What add_to_list did.
ADDED, DATED, ALREADY = "added", "dated", "already"


def target_for(kind, pk, user):
    """The activity / city / POI / event behind a quick-add, if the user may see it."""
    if kind == "activity":
        obj = get_object_or_404(Activity, pk=pk)
        ok = obj.is_visible_to(user)
    elif kind == "event":
        obj = get_object_or_404(Event, pk=pk)
        ok = obj.is_visible_to(user)
    elif kind in ("city", "poi"):
        obj = get_object_or_404(City if kind == "city" else POI, pk=pk)
        ok = obj.approval_status == ApprovalStatus.APPROVED or user.is_staff
    else:
        raise Http404
    if not ok:
        raise Http404
    return obj


def find_or_start(user, kind, target):
    """The user's existing item for ``target``, or an unsaved new one, and whether it exists.

    Adding a dated event of an activity already on the list dates that item
    rather than starting a second one (Oktoberfest -> Oktoberfest 2027).
    """
    mine = BucketListItem.objects.filter(user=user)
    if kind == "poi":
        existing = mine.filter(pois=target).first()
        return (existing, True) if existing else (BucketListItem(user=user), False)
    existing = mine.filter(**{kind: target}).first()
    if existing:
        return existing, True
    if kind == "event" and target.related_activity_id:
        undated = mine.filter(activity_id=target.related_activity_id, event__isnull=True).first()
        if undated:
            undated.event = target
            return undated, False
        return BucketListItem(user=user, activity_id=target.related_activity_id, event=target), False
    return BucketListItem(user=user, **{kind: target}), False


@transaction.atomic
def add_to_list(user, kind, target):
    """Put ``target`` on the user's list. Returns the item and ADDED, DATED or ALREADY."""
    item, exists = find_or_start(user, kind, target)
    if exists:
        return item, ALREADY
    was_saved = item.pk is not None
    item.save()
    if kind == "poi":
        item.pois.add(target)
    return item, DATED if was_saved else ADDED
