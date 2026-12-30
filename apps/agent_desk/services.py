"""The agent desk's operations (travel-agent plan TA2). Views, the admin and the scheduled job go through
these; the stage rules, who may read a request, the reply clock and the alerts live here.

Alerts name the request by number only: an email never carries a message, a price or trip details.
"""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.core.staff import is_staff_member
from apps.notifications.services import notify, notify_staff
from apps.trips.models import Contact, TripGrant, TripRole

from .models import AgentProfile, ConversationView, HelpRequest, Message

# Bump when the notice on the request form changes (templates/agent_desk/_notice.html).
NOTICE_VERSION = "2026-12-29"
# Business days are Monday to Friday, US Eastern; holidays aren't counted (James, 2026-12-29).
BUSINESS_ZONE = ZoneInfo("America/New_York")
REPLY_BUSINESS_DAYS = 2
LIMIT_WINDOW = timedelta(days=30)
CLOSE_AFTER_TRIP = timedelta(days=14)
KEEP = timedelta(days=365)
STAFF_VIEW_LASTS = timedelta(hours=1)

MEMBER, AGENT, STAFF = "member", "agent", "staff"
Stage = HelpRequest.Stage
Reason = HelpRequest.CloseReason


class Refused(Exception):
    """The operation isn't allowed just now; the message is for the person."""


# ------------------------------------------------------------------------------- who


def offered_to(user):
    """The agent ``user`` may see and ask, or None: everyone once switched on, pilot members before."""
    profile = AgentProfile.objects.select_related("vendor", "featured_media", "user").order_by("pk").first()
    if profile is None or not profile.is_open:
        return None
    if profile.is_active:
        return profile
    if user.is_authenticated and (user == profile.user or profile.pilot_members.filter(pk=user.pk).exists()):
        return profile
    return None


def desk_of(user):
    """The open agent profile that is ``user``'s own. The only thing that opens the desk."""
    if not user.is_authenticated:
        return None
    profile = AgentProfile.objects.select_related("vendor", "user").filter(user=user).first()
    return profile if profile and profile.is_open else None


def part_of(user, request):
    """``user``'s part in ``request``: MEMBER, AGENT, STAFF or None (answer None with a 404)."""
    if request.member_id == user.pk:
        return MEMBER
    desk = desk_of(user)
    if desk and desk.pk == request.agent_id:
        return AGENT
    return STAFF if is_staff_member(user) else None


def staff_has_opened(user, request):
    since = timezone.now() - STAFF_VIEW_LASTS
    return request.staff_views.filter(staff=user, viewed_at__gte=since).exists()


def record_staff_view(user, request, reason):
    if not is_staff_member(user):
        raise Refused("Only staff can do that.")
    return ConversationView.objects.create(request=request, staff=user, reason=reason)


# ------------------------------------------------------------------------------- the reply clock


def reply_due(since):
    """When a reply to words sent at ``since`` is late."""
    due = since.astimezone(BUSINESS_ZONE)
    if due.weekday() >= 5:  # a weekend message counts from the start of Monday
        due = datetime.combine(due.date() + timedelta(days=7 - due.weekday()), time.min, BUSINESS_ZONE)
    left = REPLY_BUSINESS_DAYS
    while left:
        due += timedelta(days=1)
        left -= due.weekday() < 5
    return due


def is_overdue(request, now=None):
    return bool(
        request.is_open and request.waiting_since and (now or timezone.now()) > reply_due(request.waiting_since)
    )


# ------------------------------------------------------------------------------- opening


def try_again_on(agent, now=None):
    """The date new requests start again when the monthly limit is reached, else None."""
    now = now or timezone.now()
    recent = list(
        agent.requests.filter(created_at__gt=now - LIMIT_WINDOW)
        .order_by("created_at")
        .values_list("created_at", flat=True)
    )
    if len(recent) < agent.monthly_limit:
        return None
    return timezone.localdate(recent[len(recent) - agent.monthly_limit] + LIMIT_WINDOW)


def paused_message(agent):
    """Why a new request can't be sent just now, or "" when it can."""
    if agent.is_away:
        back = agent.back_on
        until = f" until {back:%B} {back.day}" if back and back >= timezone.localdate() else ""
        return f"{agent.vendor.name} is away{until}. New requests are paused."
    again = try_again_on(agent)
    if again:
        return f"{agent.vendor.name} has as many requests as they can take. Try again from {again:%B} {again.day}."
    return ""


def open_trip_request(trip):
    return HelpRequest.objects.filter(trip=trip).exclude(stage=Stage.CLOSED).first()


def open_request(member, agent, details, *, goals=()):
    """Send a new request. ``details`` are the validated form fields, ``trip`` among them."""
    trip = details.get("trip")
    with transaction.atomic():
        # Locking the profile keeps two senders from both taking the last place this month.
        agent = AgentProfile.objects.select_for_update().get(pk=agent.pk)
        offered = offered_to(member)
        if offered is None or offered.pk != agent.pk or member.pk == agent.user_id:
            raise Refused("You can't send this agent a request.")
        if paused := paused_message(agent):
            raise Refused(paused)
        if details["home_state"] not in agent.states_served:
            raise Refused(f"{agent.vendor.name} can't help people in your state.")
        if trip:
            if trip.created_by_id != member.pk or trip.deleted_at:
                raise Refused("Only the person who made a trip can ask for help with it.")
            if open_trip_request(trip):
                raise Refused("That trip already has an open request.")
        else:
            if not goals or any(goal.user_id != member.pk for goal in goals):
                raise Refused("Choose a trip, or some of your bucket-list goals.")
            if member.help_requests.filter(awaits_trip=True, trip=None).exclude(stage=Stage.CLOSED).exists():
                raise Refused("You already have an open request without a trip.")
        now = timezone.now()
        request = HelpRequest.objects.create(
            agent=agent,
            member=member,
            awaits_trip=trip is None,
            notice_version=NOTICE_VERSION,
            notice_accepted_at=now,
            waiting_since=now,
            **details,
        )
        if not trip:
            request.goals.set(goals)
    _tell(agent.user, request, "New request for help", f"Request #{request.pk} is waiting for you.")
    return request


def connect_trip(member, request, trip):
    if request.member_id != member.pk or not request.is_open or request.trip_id:
        raise Refused("A trip can't be linked to this request.")
    if trip.created_by_id != member.pk or trip.deleted_at or open_trip_request(trip):
        raise Refused("That trip can't be linked.")
    request.trip, request.awaits_trip = trip, False
    request.save(update_fields=["trip", "awaits_trip", "updated_at"])
    if request.stage == Stage.BOOKED:
        _add_contact(request)


# ------------------------------------------------------------------------------- talking and stages


def _tell(user, request, title, body):
    notify(user, "agent_request", title, body, reverse("agent_desk:request", args=[request.pk]), obj=request)


def _locked(request):
    """The request as it is now, held until the transaction ends."""
    return HelpRequest.objects.select_for_update().get(pk=request.pk)


def _require_open(request):
    if not request.is_open:
        raise Refused("This request is closed.")


def _require(user, request, part):
    if part_of(user, request) != part:
        raise Refused("You can't do that to this request.")


def reply(user, request, body, *, price=None, expires_on=None, attachment=None):
    """Add a message. From the agent it may be a quote; that moves the request to Quoted."""
    part = part_of(user, request)
    if part not in (MEMBER, AGENT):
        raise Refused("You can't write in this conversation.")
    is_quote = price is not None or bool(expires_on) or bool(attachment)
    if part == MEMBER and is_quote:
        raise Refused("Only the agent can send a quote.")
    with transaction.atomic():
        request = _locked(request)
        _require_open(request)
        now = timezone.now()
        message = Message.objects.create(
            request=request,
            author=user,
            body=body,
            price=price,
            expires_on=expires_on,
            attachment=attachment or "",
        )
        if part == AGENT:
            request.first_reply_at = request.first_reply_at or now
            request.waiting_since = request.overdue_alerted_at = None
            if request.stage != Stage.BOOKED:
                if is_quote:
                    request.stage = Stage.QUOTED
                elif request.stage == Stage.NEW:
                    request.stage = Stage.WORKING
        else:
            request.waiting_since = request.waiting_since or now
        request.save()
    other = request.member if part == AGENT else request.agent.user
    notify(
        other,
        "agent_message",
        "You have a new message",
        f"There's a new message about request #{request.pk}. Sign in to read it.",
        reverse("agent_desk:request", args=[request.pk]),
        obj=request,
    )
    return message


def mark_working(user, request):
    _require(user, request, AGENT)
    with transaction.atomic():
        request = _locked(request)
        if request.stage not in (Stage.NEW, Stage.QUOTED):
            raise Refused("This request can't go to Working from here.")
        request.stage = Stage.WORKING
        request.save(update_fields=["stage", "updated_at"])
    _tell(request.member, request, "Your request was updated", f"Request #{request.pk} is now being worked on.")


def mark_booked(user, request, kind):
    _require(user, request, AGENT)
    if kind not in HelpRequest.BookedKind.values:
        raise Refused("Say what was booked.")
    with transaction.atomic():
        request = _locked(request)
        _require_open(request)
        if request.stage == Stage.BOOKED:
            raise Refused("This request is already marked as booked.")
        request.stage, request.booked_kind, request.booked_at = Stage.BOOKED, kind, timezone.now()
        request.save(update_fields=["stage", "booked_kind", "booked_at", "updated_at"])
        _add_contact(request)
    _tell(request.member, request, "Your request was updated", f"Request #{request.pk} is marked as booked.")


def _close(request, reason):
    request.stage, request.close_reason, request.closed_at = Stage.CLOSED, reason, timezone.now()
    request.waiting_since = None
    request.save(update_fields=["stage", "close_reason", "closed_at", "waiting_since", "updated_at"])
    end_access(request)  # by every route, in the same transaction


def close(user, request, reason):
    """The agent closes a request that didn't get as far as a booking."""
    _require(user, request, AGENT)
    if reason not in (Reason.DECLINED, Reason.NO_REPLY):
        raise Refused("Say why it's closing.")
    with transaction.atomic():
        request = _locked(request)
        if request.stage not in (Stage.NEW, Stage.WORKING, Stage.QUOTED):
            raise Refused("This request can't be closed from here.")
        _close(request, reason)
    _tell(request.member, request, "Your request was closed", f"Request #{request.pk} was closed.")


def withdraw(user, request):
    _require(user, request, MEMBER)
    with transaction.atomic():
        request = _locked(request)
        _require_open(request)
        _close(request, Reason.WITHDRAWN)
    if request.agent.is_open:
        _tell(request.agent.user, request, "A request was withdrawn", f"Request #{request.pk} was withdrawn.")


def set_away(user, is_away, back_on=None):
    agent = desk_of(user)
    if agent is None:
        raise Refused("Only the agent can do that.")
    agent.is_away, agent.back_on = is_away, back_on if is_away else None
    agent.save(update_fields=["is_away", "back_on", "updated_at"])


def agent_left(agent):
    """The agent is no longer open to anyone: close what's open and tell those members. Returns how many."""
    with transaction.atomic():
        requests = list(agent.requests.select_for_update().exclude(stage=Stage.CLOSED))
        for request in requests:
            _close(request, Reason.UNAVAILABLE)
    for request in requests:
        _tell(
            request.member,
            request,
            "Your travel agent is no longer available",
            f"Request #{request.pk} was closed. Your conversation and any bookings are still yours.",
        )
    return len(requests)


# ------------------------------------------------------------------------------- the trip


def trip_access(request):
    """The role the request's agent holds on its trip, or None."""
    if not request.trip_id or request.agent.user_id is None:
        return None
    grants = TripGrant.objects.filter(trip_id=request.trip_id, user_id=request.agent.user_id)
    return grants.values_list("role", flat=True).first()


def _may_change_access(user, request):
    return request.trip_id is not None and request.trip.created_by_id == user.pk and request.member_id == user.pk


def let_in(user, request):
    """The trip's creator gives the agent the bookings-only role. A friend's role is left as it is."""
    with transaction.atomic():
        request = _locked(request)
        _require_open(request)
        agent = request.agent
        if not _may_change_access(user, request) or request.trip.deleted_at or not agent.is_open:
            raise Refused("Only the person who made the trip can let the agent in.")
        held = trip_access(request)
        if held and held != TripRole.AGENT:
            raise Refused(f"{agent.vendor.name} is already on this trip, and keeps that access.")
        if held:
            return
        TripGrant.objects.create(
            trip=request.trip, user=agent.user, role=TripRole.AGENT, granted_by=user, notify_changes=False
        )
        if request.stage == Stage.BOOKED:
            _add_contact(request)
    _tell(agent.user, request, "You can now see a trip", f"Request #{request.pk}'s trip is open to you for bookings.")


def end_access(request):
    """Take the bookings role away again. Any other role the agent holds on the trip stays."""
    if request.trip_id and request.agent.user_id:
        TripGrant.objects.filter(trip_id=request.trip_id, user_id=request.agent.user_id, role=TripRole.AGENT).delete()


def remove_access(user, request):
    if not _may_change_access(user, request):
        raise Refused("Editors can remove the agent on the trip's People page.")
    end_access(request)


CONTACT_ROLE = "Travel agent"
NOT_MONITORED = (
    "Messages on the site aren't monitored around the clock. If something goes wrong while you're "
    "travelling, call the airline or hotel first."
)


def _add_contact(request):
    """A booked trip carries the agent's emergency number with its other contacts (so it's in the
    booklet and the offline copy too). ``trips`` knows nothing about requests, hence a plain contact."""
    if request.trip_id:
        Contact.objects.update_or_create(
            trip_id=request.trip_id,
            name=request.agent.vendor.name,
            role=CONTACT_ROLE,
            defaults={"phone": request.agent.emergency_phone, "notes": NOT_MONITORED},
        )


# ------------------------------------------------------------------------------- the scheduled job


def alert_overdue(now=None):
    """Tell staff, once, about each request left without a reply too long."""
    now = now or timezone.now()
    waiting = HelpRequest.objects.exclude(stage=Stage.CLOSED).filter(
        waiting_since__isnull=False, overdue_alerted_at=None
    )
    late = [request for request in waiting if is_overdue(request, now)]
    for request in late:
        notify_staff(
            "agent_overdue",
            "A travel agent reply is overdue",
            f"Request #{request.pk} has had no reply for {REPLY_BUSINESS_DAYS} business days.",
            reverse("agent_desk:overview"),
            obj=request,
        )
        HelpRequest.objects.filter(pk=request.pk).update(overdue_alerted_at=now)
    return len(late)


def _closes_on(request):
    """The date a booked request closes itself."""
    if request.trip:
        return request.trip.end_date + CLOSE_AFTER_TRIP
    if request.date_to:
        return request.date_to + CLOSE_AFTER_TRIP
    return timezone.localdate(request.booked_at + KEEP)


def close_finished(today=None):
    today = today or timezone.localdate()
    finished = [
        request
        for request in HelpRequest.objects.filter(stage=Stage.BOOKED).select_related("trip")
        if today > _closes_on(request)
    ]
    for request in finished:
        with transaction.atomic():
            _close(request, Reason.FINISHED)
    return len(finished)


def _delete_on(request):
    """12 months after closing, or after the trip if something was booked."""
    closed = timezone.localdate(request.closed_at)
    if not request.booked_at:
        return closed + KEEP
    ended = request.trip.end_date if request.trip else request.date_to
    return (ended or closed) + KEEP


def delete_old(today=None):
    """Delete old closed requests, their messages and their files (a signal removes the files)."""
    today = today or timezone.localdate()
    due = [
        request.pk
        for request in HelpRequest.objects.filter(stage=Stage.CLOSED).select_related("trip")
        if today >= _delete_on(request)
    ]
    HelpRequest.objects.filter(pk__in=due).delete()
    return len(due)
