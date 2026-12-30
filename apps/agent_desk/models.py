"""Help from a travel agent (docs/plans/travel-agent.md). The business itself is a ``vendors.Vendor``;
what makes it our agent is the profile here."""

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

from apps.core.models import TimeStampedModel
from apps.core.storage import private_storage

from .states import US_STATES


class AgentProfileQuerySet(models.QuerySet):
    def shown(self):
        """The agent the site offers, or None. There is one (decision 1); a second needs no schema change."""
        # No states, no page: validation stops switching on without them, this covers the rest.
        return (
            self.filter(is_active=True, user__is_active=True, vendor__is_active=True)
            .exclude(states_served=[])
            .select_related("vendor", "featured_media")
            .order_by("pk")
            .first()
        )


class AgentProfile(TimeStampedModel):
    vendor = models.OneToOneField("vendors.Vendor", on_delete=models.PROTECT, related_name="agent_profile")
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="agent_profile",
        help_text="The agent's own login. Never a staff account: staff can see every trip and passport.",
    )
    featured_media = models.ForeignKey(
        "media_app.Media", on_delete=models.SET_NULL, null=True, blank=True, related_name="agent_profiles"
    )
    host_agency = models.CharField(max_length=200, blank=True, help_text="The agency they sell through, if any.")
    credentials = models.TextField(blank=True, help_text="One per line, including seller-of-travel registrations.")
    specialties = models.TextField(blank=True, help_text="One per line.")
    states_served = ArrayField(
        models.CharField(max_length=2, choices=US_STATES),
        default=list,
        blank=True,
        help_text="Where they're cleared to sell travel. The page can't be switched on with none.",
    )
    monthly_limit = models.PositiveSmallIntegerField(
        "Monthly limit",
        default=20,
        validators=[MinValueValidator(1)],
        help_text="New requests pause once this many arrive in any 30 days.",
    )
    how_paid = models.TextField(
        "How they're paid", blank=True, help_text="Including any fees they charge travellers. Shown on the page."
    )
    emergency_phone = models.CharField(
        max_length=40, blank=True, help_text="Shown only on booked trips, never on the agent's page."
    )
    is_away = models.BooleanField("Away", default=False, help_text="Pauses new requests.")
    back_on = models.DateField("Back on", null=True, blank=True)
    is_active = models.BooleanField("Switched on", default=False, help_text="Shows the agent's page to everyone.")
    pilot_members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="piloted_agents",
        help_text="While switched off, only these members (and staff) see the page and can send requests.",
    )

    objects = AgentProfileQuerySet.as_manager()

    class Meta:
        db_table = "agent_profiles"

    def __str__(self):
        return self.vendor.name

    @property
    def is_open(self):
        """Working for anyone at all: everyone, or the pilot members."""
        return bool(
            self.states_served
            and self.vendor.is_active
            and self.user is not None
            and self.user.is_active
            and (self.is_active or self.pilot_members.exists())
        )

    @property
    def state_names(self):
        return sorted(name for code, name in US_STATES if code in self.states_served)

    def clean(self):
        errors = {}
        user = self.user
        if user and (user.is_staff or user.is_superuser or user.can_access_staff):
            errors["user"] = "A staff account can't be the agent: staff can see every trip and passport."
        if self.is_active and not user:
            errors["is_active"] = "Choose the agent's login before switching the page on."
        elif self.is_active and not self.states_served:
            errors["is_active"] = "Choose the states the agent may sell to before switching the page on."
        if errors:
            raise ValidationError(errors)


class HelpRequest(TimeStampedModel):
    """One request for help, from a trip or from bucket-list goals. Stage changes go through
    ``services``; nothing else should set ``stage``."""

    class Stage(models.TextChoices):
        NEW = "new", "New"
        WORKING = "working", "Working"
        QUOTED = "quoted", "Quoted"
        BOOKED = "booked", "Booked"
        CLOSED = "closed", "Closed"

    class CloseReason(models.TextChoices):
        DECLINED = "declined", "The agent declined"
        NO_REPLY = "no_reply", "No reply"
        WITHDRAWN = "withdrawn", "Withdrawn by the member"
        FINISHED = "finished", "Trip finished"
        UNAVAILABLE = "unavailable", "The agent is no longer available"

    class BookedKind(models.TextChoices):
        FLIGHTS = "flights", "Flights"
        HOTELS = "hotels", "Hotels"
        BOTH = "both", "Flights and hotels"

    agent = models.ForeignKey(AgentProfile, on_delete=models.PROTECT, related_name="requests")
    member = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="help_requests")
    trip = models.ForeignKey(
        "trips.Trip", on_delete=models.SET_NULL, null=True, blank=True, related_name="help_requests"
    )
    goals = models.ManyToManyField("bucketlists.BucketListItem", blank=True, related_name="help_requests")
    # Holds the member's one request without a trip. Cleared on linking a trip, so deleting that trip later is safe.
    awaits_trip = models.BooleanField(default=False)

    what_help = models.TextField("What would you like help with?", max_length=4000)
    contact = models.CharField("How should the agent reach you?", max_length=200)
    home_state = models.CharField("Your home state", max_length=2, choices=US_STATES)
    date_from = models.DateField("Earliest date", null=True, blank=True)
    date_to = models.DateField("Latest date", null=True, blank=True)
    flexibility = models.CharField("How flexible are the dates?", max_length=200, blank=True)
    adults = models.PositiveSmallIntegerField(null=True, blank=True)
    children = models.PositiveSmallIntegerField(null=True, blank=True)
    departure_city = models.CharField("Leaving from", max_length=100, blank=True)
    budget = models.CharField("Budget range", max_length=100, blank=True)

    stage = models.CharField(max_length=10, choices=Stage.choices, default=Stage.NEW)
    close_reason = models.CharField(max_length=12, choices=CloseReason.choices, blank=True)
    booked_kind = models.CharField(max_length=8, choices=BookedKind.choices, blank=True)
    notice_version = models.CharField(max_length=20)
    notice_accepted_at = models.DateTimeField()
    # The reply clock: when the member's oldest unanswered words arrived, and whether staff were told.
    waiting_since = models.DateTimeField(null=True, blank=True)
    overdue_alerted_at = models.DateTimeField(null=True, blank=True)
    first_reply_at = models.DateTimeField(null=True, blank=True)
    booked_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "agent_requests"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["trip"], condition=~models.Q(stage="closed"), name="agent_one_open_request_per_trip"
            ),
            models.UniqueConstraint(
                fields=["member"],
                condition=~models.Q(stage="closed") & models.Q(awaits_trip=True, trip__isnull=True),
                name="agent_one_open_request_without_trip",
            ),
        ]

    def __str__(self):
        return f"Request {self.pk}"

    @property
    def is_open(self):
        return self.stage != self.Stage.CLOSED


class Message(TimeStampedModel):
    """One message in a request's conversation. A quote is a message with a price, expiry date or PDF."""

    request = models.ForeignKey(HelpRequest, on_delete=models.CASCADE, related_name="messages")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    body = models.TextField("Message", max_length=4000)
    price = models.DecimalField("Price (USD)", max_digits=10, decimal_places=2, null=True, blank=True)
    expires_on = models.DateField("Quote expires", null=True, blank=True)
    attachment = models.FileField(
        "PDF", storage=private_storage, upload_to="agent_desk/%Y/%m/", max_length=300, blank=True
    )

    class Meta:
        db_table = "agent_messages"
        ordering = ["created_at", "pk"]

    @property
    def is_quote(self):
        return bool(self.price is not None or self.expires_on or self.attachment)


class ConversationView(models.Model):
    """A member of staff opened a conversation: who, when and why (privacy page)."""

    request = models.ForeignKey(HelpRequest, on_delete=models.CASCADE, related_name="staff_views")
    staff = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    reason = models.CharField("Why are you opening it?", max_length=300)
    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "agent_staff_views"
        ordering = ["-viewed_at"]
