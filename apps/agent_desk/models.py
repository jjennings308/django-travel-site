"""Help from a travel agent (docs/plans/travel-agent.md). The business itself is a ``vendors.Vendor``;
what makes it our agent is the profile here."""

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

from apps.core.models import TimeStampedModel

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
