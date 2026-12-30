"""Trip actions that touch more than one model (AGENTS.md: multi-step actions live here)."""

from django.db.models import Count, F, Q, Window
from django.db.models.functions import RowNumber

from .models import Traveler, Trip, TripGrant, TripRole


def traveller_circle(user, trip=None):
    """The travellers ``user`` may pick for a trip: themselves, everyone on a trip they can open
    (and the accounts with access to one), and whoever is already on ``trip``. Never the whole
    site's roster (trip-settings critique 2026-12-24, F2).

    ``same_name`` / ``name_number`` let identical names be told apart without another query.
    """
    mine = Q(pk__in=[])
    if user is not None and user.is_authenticated:
        # A travel agent helping with a trip shares no travellers with it, in either direction.
        helping = TripGrant.objects.filter(user=user, role=TripRole.AGENT).values("trip_id")
        shared = Trip.objects.visible_to(user).exclude(pk__in=helping)
        grants = TripGrant.objects.filter(trip__in=shared).exclude(role=TripRole.AGENT)
        mine = Q(trips__in=shared) | Q(user__pk__in=grants.values("user_id")) | Q(user=user)
    if trip is not None and trip.pk:
        mine |= Q(trips=trip)
    return (
        Traveler.objects.filter(pk__in=Traveler.objects.filter(mine).values("pk"))
        .select_related("user")
        .annotate(
            same_name=Window(Count("pk"), partition_by=[F("name")]),
            name_number=Window(RowNumber(), partition_by=[F("name")], order_by="pk"),
        )
        .order_by("name", "pk")
    )


def traveller_label(traveller):
    """The name, plus the account (or a number) when two people in the list share it."""
    if getattr(traveller, "same_name", 1) < 2:
        return traveller.name
    if traveller.user_id:
        return f"{traveller.name} ({traveller.user.username})"
    return f"{traveller.name} (no account {traveller.name_number})"


def add_traveller(trip, name, match=None):
    """Put someone typed by name on ``trip``: ``match`` when the form found them in the circle,
    otherwise a new person."""
    trip.travelers.add(match or Traveler.objects.create(name=name))
