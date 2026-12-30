"""A visitor's temporary list, "Your list" on screen (docs/plans/done/visitor-shortlist.md VS1).

Everything about it lives here: it is kept in the session as (kind, id) pairs, never a copy of the
item; at most ``MAX_ITEMS``; gone ``KEPT_FOR`` after the last change; only what a signed-out visitor
may see; and turned into ``BucketListItem``s when an account claims it. Nothing else touches the
session key.
"""

from datetime import datetime, timedelta

from django.contrib.auth.models import AnonymousUser
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from .services import ALREADY, add_to_list, target_for

SESSION_KEY = "shortlist"
MAX_ITEMS = 25
# Django's default session age (also 14 days) restarts on each change; this is the list's own clock.
KEPT_FOR = timedelta(days=14)
# Activities before events, so an event dates its activity's goal instead of starting a second one.
CLAIM_ORDER = ("activity", "city", "poi", "event")
FULL_MESSAGE = f"Your list is full ({MAX_ITEMS}). Create an account to keep adding."


class ListFull(Exception):
    pass


def _changed(request):
    stored = request.session.get(SESSION_KEY)
    return datetime.fromisoformat(stored["changed"]) if stored else None


def entries(request):
    """The (kind, id) pairs on the list, oldest first; empty once it has expired."""
    changed = _changed(request)
    if changed is None or timezone.now() - changed > KEPT_FOR:
        return []
    return [(kind, pk) for kind, pk in request.session[SESSION_KEY]["items"]]


def count(request):
    """For the header: no queries, so an item that has since been hidden counts until the page is opened."""
    return len(entries(request))


def expires_at(request):
    return _changed(request) + KEPT_FOR if entries(request) else None


def clear(request):
    request.session.pop(SESSION_KEY, None)


def _store(request, pairs, changed):
    if pairs:
        request.session[SESSION_KEY] = {"items": [list(pair) for pair in pairs], "changed": changed.isoformat()}
    else:
        clear(request)


def _visible(kind, pk):
    """The item, if a signed-out visitor may see it, else None."""
    try:
        return target_for(kind, pk, AnonymousUser())
    except Http404:
        return None


def items(request):
    """(kind, item) for each entry still visible; the rest drop off without restarting the clock."""
    pairs = entries(request)
    found = [(kind, pk, _visible(kind, pk)) for kind, pk in pairs]
    shown = [(kind, target) for kind, _pk, target in found if target is not None]
    if len(shown) < len(pairs):
        _store(request, [(kind, pk) for kind, pk, target in found if target is not None], _changed(request))
    return shown


def summary(request, newest=6):
    """What a list box shows: the size, the names last added (oldest of them first) and how many more there are."""
    names = [target.name for _kind, target in items(request)]
    return {"count": len(names), "names": names[-newest:], "more": max(len(names) - newest, 0)}


def add(request, kind, pk):
    """Add one approved catalogue item (404 otherwise). Returns the item and whether it is new to the list."""
    target = target_for(kind, pk, AnonymousUser())
    pairs = entries(request)
    if (kind, pk) in pairs:
        return target, False
    if len(pairs) >= MAX_ITEMS:
        raise ListFull
    _store(request, [*pairs, (kind, pk)], timezone.now())
    return target, True


def remove(request, kind, pk):
    pairs = entries(request)
    if (kind, pk) in pairs:
        _store(request, [pair for pair in pairs if pair != (kind, pk)], timezone.now())


@transaction.atomic
def claim(request, user):
    """Copy the list onto ``user``'s bucket list, skipping what's there. Returns the goals added or dated.
    The session copy is left alone: the caller decides when to ``clear`` it."""
    claimed = []
    for kind, pk in sorted(entries(request), key=lambda pair: CLAIM_ORDER.index(pair[0])):
        target = _visible(kind, pk)
        if target is None:
            continue
        item, outcome = add_to_list(user, kind, target)
        if outcome != ALREADY:
            claimed.append(item)
    return claimed
