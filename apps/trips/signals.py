"""Keep ``Traveler`` and the auth user in step.

The rule is one-way: **every account is a traveler, but not every traveler
has an account.** Saving an account therefore links the traveler row that
already carries that person's trips and notes, or creates one if the roster
does not know them yet. Saving a traveler links it to a matching account if
one exists, and does nothing when none does — an accountless traveler is the
normal case, not a gap to fill.

An account someone signs up for themselves always gets a new row. Otherwise,
both directions match on the exact name (``first_name last_name``, falling
back to the username) and only when the answer is unique: two rows called the
same thing means the roster needs ``dedupe_travelers``, and guessing which
row is the person would attach someone's login to a stranger's trips. Links
are written with a queryset ``update()`` so neither receiver can re-enter the
other.
"""

from django.contrib.auth import get_user_model
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import Signal, receiver

from apps.core.current import get_user

from .models import Confirmation, ConfirmationFile, Lodging, TransportLeg, Traveler, TripGrant, TripRole

User = get_user_model()

# Sent once a day by manage.py send_trip_digests; apps above trips hook their daily jobs onto it
# (reviews: trip rating prompts, site roadmap R17). Receivers may return a line to print.
daily_run = Signal()


def display_name(user):
    """The name a traveler row for this account would carry."""
    return user.get_full_name() or user.username


@receiver(post_save, sender=User)
def ensure_traveler_for_user(sender, instance, **kwargs):
    """Every account is a traveler: link the right row, or make one."""
    if Traveler.objects.filter(user_id=instance.pk).exists():
        return
    if getattr(instance, "_self_registered", False):
        # A name proves nothing about a stranger: linking would hand them that traveller's passport
        # and programs (visitor-shortlist plan VS2; decided by James 2026-12-29).
        Traveler.objects.create(name=display_name(instance), user=instance)
        return
    matches = list(
        Traveler.objects.filter(name=display_name(instance), user=None).order_by("pk").values_list("pk", flat=True)
    )
    if len(matches) == 1:
        Traveler.objects.filter(pk=matches[0], user=None).update(user=instance)
    elif not matches:
        Traveler.objects.create(name=display_name(instance), user=instance)
    # Several rows share the name: leave the account unlinked rather than
    # guess. The account still works; only the traveler link is deferred.


@receiver(post_save, sender=Traveler)
def link_traveler_to_account(sender, instance, **kwargs):
    """A traveler whose name matches an unclaimed account is linked to it."""
    if instance.user_id:
        return
    claimed = set(Traveler.objects.exclude(user=None).values_list("user_id", flat=True))
    candidates = [user for user in User.objects.all() if user.pk not in claimed and display_name(user) == instance.name]
    if len(candidates) == 1:
        linked = Traveler.objects.filter(pk=instance.pk, user=None).update(user=candidates[0])
        if linked:
            # Keep the saved instance truthful: the queryset update above
            # never touches it, and the creator's object must not read back
            # as unlinked moments after the link was made.
            instance.user_id = candidates[0].pk
    # Zero candidates is the ordinary case; several means two accounts answer
    # to one name and need an administrator to say which is which.


@receiver(post_save, sender=TripGrant, dispatch_uid="notify_trip_access_granted")
def tell_new_grantee(sender, instance, created, raw=False, **kwargs):
    """Someone was given access to a trip: tell them, unless they granted it to
    themselves (creating a trip or "Plan a trip" gives the creator an editor grant)."""
    if not created or raw or instance.granted_by_id == instance.user_id or getattr(instance, "_quiet", False):
        return
    if instance.role == TripRole.AGENT:  # agent_desk tells them, without trip details
        return
    from django.urls import reverse

    from apps.notifications.services import notify

    trip, giver = instance.trip, instance.granted_by
    who = (giver.get_full_name() or giver.username) if giver else "Our team"
    role = instance.get_role_display().lower()
    notify(
        instance.user,
        "trip_access_granted",
        f"You were added to “{trip.name}”",
        f"{who} gave you access to the trip “{trip.name}” ({trip.start_date:%b} {trip.start_date.day} – "
        f"{trip.end_date:%b} {trip.end_date.day}, {trip.end_date.year}) as {role}.",
        reverse("trips:trip_detail", args=[trip.pk]),
        obj=trip,
    )


@receiver(post_delete, sender=ConfirmationFile, dispatch_uid="delete_confirmation_file")
def delete_confirmation_file(sender, instance, **kwargs):
    """A removed ticket or document (or one whose confirmation was deleted) leaves no stored
    file behind in private storage (site roadmap R5)."""
    if instance.file:
        instance.file.storage.delete(instance.file.name)


@receiver(pre_save, sender=TransportLeg, dispatch_uid="leg_added_by")
@receiver(pre_save, sender=Lodging, dispatch_uid="stay_added_by")
@receiver(pre_save, sender=Confirmation, dispatch_uid="confirmation_added_by")
def note_who_added(sender, instance, raw=False, **kwargs):
    """Whichever way a journey, stay or confirmation is made, record who made it: it's what lets a
    travel agent change their own and nothing else."""
    if not raw and instance._state.adding and instance.added_by_id is None:
        instance.added_by = get_user()


def _connect_idea_return():
    """An idea goes back on the Ideas shelf when what it became is deleted (day-first plan P6)."""
    from .ideas import PLACEABLE, return_to_shelf

    for model in PLACEABLE:
        post_delete.connect(return_to_shelf, sender=model, dispatch_uid=f"idea_return_{model.__name__}")


_connect_idea_return()
