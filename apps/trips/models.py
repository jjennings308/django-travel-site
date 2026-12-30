"""Relational schema for itinerary content.

The general rule: anything you would filter, sort, or join on is a column.
Anything whose *shape* changes from day to day is JSON in ``Section.content``.

Section payload shapes by ``section_type``
-------------------------------------------

``logistics_table``
    A two-column table of logistics (times, costs, who-to-ask-for).
    ``{"columns": [str, ...], "rows": [[cell, ...], ...]}``
    ``rows`` is positional and must line up with ``columns``.

``travel``
    Intro and reference rows for the legs placed in it (``TransportLeg.section``).
    ``{"intro"?: str, "columns"?: [str, ...], "rows"?: [[cell, ...], ...]}``

``note``
    An optional heading (the section's ``title``), a tone and paragraphs (day-first plan P3). With a
    tone it is drawn as a callout; a paragraph starting "• " is a bullet.
    ``{"tone": "" | "tip" | "warning" | "critical", "paragraphs": [str, ...]}``

Phases, callouts, free text and "choose your adventure" sections were retired (retire-old-section-types
S2, trips 0051): notes and "choose one" groups replace them. Word documents still parse into them, and
``apps/trips/day_first.py`` maps them on import and when an old history snapshot is restored.

Every payload is a JSON *object*, never a bare list or string, so new keys can
be added later without a migration. Renderers should tolerate missing keys and
fall back to omitting the block rather than raising.

Trip status and booking tasks
----------------------------

``Trip.status`` is a *label* for how far along planning is
(``starting`` → ``fleshing_out`` → ``confirming`` → ``ready_to_go``). It is not
an access-control mechanism and nothing should be built that treats it as one.

``BookingTask`` holds what is still outstanding. ``Trip.is_ready`` and
``Trip.outstanding_booking_tasks`` read across to it — that relationship is why
``status`` is trustworthy rather than decorative. A task may belong to a trip
alone, or optionally to a day and/or a confirmation; both links are
``SET_NULL`` so tidying up a day or a confirmation never destroys the task.

Per-day rosters
---------------

``Day.travelers`` is blank for the common case where the whole group is
together, so most trips need no per-day data at all. ``Day.roster`` resolves
that to the effective travelers for the day, and ``Day.is_split`` says whether
a day narrows the trip. Only a day that actually splits the trip should name
travelers; ``DayAdminForm`` rejects a roster naming someone who is not on the
trip at all.

Ownership and soft delete
-------------------------

``Trip.created_by`` records who made the trip in the app, and is the basis for
the ``delete`` capability. It is nullable because a trip authored in the admin
has no creator, and blank is meaningful rather than missing: those trips were
curated, so only staff may delete them.

``Trip.deleted_at`` makes deletion reversible. A trip owns its days, sections,
meals, confirmations and contacts, so a hard delete would take all of that
away on one misclick with no way back. ``soft_delete()`` only stamps the field;
``TripQuerySet.live()`` hides those trips from every read path, and
``restore()`` brings them back. The residue is deliberate — an app about
remembering trips should not be the place data goes missing.

Comments
--------

``Comment`` is a ``GenericForeignKey``, not a ``Trip`` foreign key. Discussion
belongs in different places — the trip as a whole, a day that has split, a
booking task whose wording is disputed — and the point of the AI work in V3 is
annotating a *specific* day or task rather than the trip generally. A
``Trip``-only comment would have to be loosened later, which on an existing
table means a data migration; a generic one costs nothing now.

It is flat, with no parent pointer. Threads are the obvious thing to add, and
the reason not to is that every reader of a comment list then needs to know
which nodes are collapsed, which makes the printed PDF — the actual artifact
of this app — meaningfully worse. Start flat and add replies if anyone asks.

Access is not stored on the comment. A comment inherits its parent's trip, and
``Comment.trip`` resolves that by walking the generic target; there is no
"who can see this comment" that could disagree with who can see the thing
being discussed.
"""

import os
import uuid
from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import BooleanField, Case, Exists, OuterRef, Q, Value, When
from django.utils import timezone as django_timezone

from apps.core.storage import private_storage
from apps.locations.models import POI, City

from .costs import Basis


def validate_timezone_name(value):
    """Reject timezone names the stdlib can't resolve."""
    if not value:
        return
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        raise ValidationError(
            "%(value)s is not a valid IANA timezone name.",
            params={"value": value},
            code="invalid_timezone",
        )


def get_timezone(name):
    """Return a ``tzinfo`` for an IANA name, or ``None`` if unusable.

    Returns ``None`` rather than raising so that a legacy row with a blank or
    bad timezone still renders, just without local-time conversion.
    """
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return None


def localize(value, name):
    """Return ``value`` as an aware datetime in the named zone.

    Falls back to UTC when the zone is blank or unresolvable, so a bad
    timezone degrades instead of blanking the page. Returns ``None`` for a
    missing or non-datetime ``value`` — a template resolves a missing
    variable to the *string* ``"None"``, so check the type.
    """
    if value is None or not isinstance(value, datetime):
        return None
    zone = get_timezone(name)
    if zone is None:
        zone = django_timezone.UTC
    if django_timezone.is_naive(value):
        value = django_timezone.make_aware(value, django_timezone.UTC)
    return django_timezone.localtime(value, zone)


def format_local_time(value, name):
    """Format as ``6:05 PM MST``.

    Uses ``%-I`` where the platform supports it (glibc strips the leading
    zero) and falls back to trimming it manually, so the output is stable
    across platforms rather than showing ``06:05 PM`` on Windows.
    """
    local = localize(value, name)
    if local is None:
        return None
    hour = local.strftime("%I").lstrip("0") or "0"
    return f"{hour}:{local.strftime('%M %p')} {local.strftime('%Z')}".strip()


def format_local_date(value, name):
    """Format as ``Thu, Jan 15`` — the local calendar date."""
    local = localize(value, name)
    if local is None:
        return None
    return f"{local.strftime('%a, %b')} {local.day}"


class TripQuerySet(models.QuerySet):
    def live(self):
        """Exclude soft-deleted trips.

        Deleting a trip is reversible, so "deleted" means hidden rather than
        gone. Every read path goes through here, which is what keeps a deleted
        trip out of the list, the detail page and a direct link in one place
        instead of relying on each caller to remember.
        """
        return self.filter(deleted_at__isnull=True)

    def deleted(self):
        """Soft-deleted trips. Recovery path only; see ``restore``."""
        return self.filter(deleted_at__isnull=False)

    def visible_to(self, user):
        """Trips ``user`` may read.

        Staff and superusers see everything that is not soft-deleted, which is
        what makes them useful for support without a grant on every trip. An
        inactive account sees nothing at all, so deactivating someone takes
        effect immediately rather than at their next login.

        Otherwise a trip qualifies when the user holds a grant on it. Every
        grant carries a role and the weakest role can read, so a grant is
        exactly read access — there is no half state where a trip shows up in
        a list but nothing on it will open.

        Soft-deleted trips are excluded for everyone, staff included. Recovery
        goes through ``Trip.objects.deleted()`` in the admin, so there is one
        way back in rather than a second reading of every view.
        """
        live = self.live()
        if user is None or not user.is_authenticated or not user.is_active:
            return live.none()
        if user.is_staff or user.is_superuser:
            return live
        return live.filter(grants__user=user).distinct()

    def public(self, token):
        """The trip behind a public token, or an empty queryset.

        Deliberately **not** `visible_to`, and deliberately *not* the pk: the
        public view is unauthenticated, so the only thing that grants access is
        possession of an unguessable token. A blank or unknown token finds
        nothing, which is what makes a trip with no token simply have no public
        page rather than a public page showing nothing.

        Soft-deleted trips are excluded here too. A token outliving the trip
        would otherwise keep publishing a trip somebody deliberately removed —
        including to whoever was still holding the link.
        """
        if not token:
            return self.none()
        return self.live().filter(public_token=token)


class Traveler(models.Model):
    """A person who can appear on one or more trips.

    The roster and the accounts are one-way joined: **every account is a
    traveler, but most travelers have no account.** ``user`` is the link, and
    it is nullable because a person named on a trip's roster is not thereby
    somebody who signs in. ``on_delete=SET_NULL`` means deleting an account
    never takes the traveler's trips, notes or roster memberships with it —
    the row outlives the login.

    The link is maintained by ``trips.signals``: creating an account
    links (or creates) the matching traveler by exact name, and creating a
    traveler links it back if a matching account already exists. Name matches
    are only trusted when they are unambiguous; ``dedupe_travelers`` merges
    the same-person-different-name rows that make them ambiguous.
    """

    name = models.CharField(max_length=120)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="traveler",
        help_text="The account this person signs in with, if any.",
    )
    home_airport = models.CharField(
        max_length=8,
        blank=True,
        help_text="IATA code, e.g. BOS",
    )
    dietary_notes = models.TextField(blank=True)
    mobility_notes = models.TextField(blank=True)
    passport_country = models.CharField(
        max_length=2,
        blank=True,
        help_text="ISO 3166-1 alpha-2, e.g. US",
    )

    # -- preferences: shown to the person and staff, never on a trip page ----
    class Seat(models.TextChoices):
        AISLE = "aisle", "Aisle"
        WINDOW = "window", "Window"

    class Cabin(models.TextChoices):
        ECONOMY = "economy", "Economy"
        PREMIUM_ECONOMY = "premium_economy", "Premium economy"
        BUSINESS = "business", "Business"
        FIRST = "first", "First"

    class Bed(models.TextChoices):
        KING = "king", "King"
        QUEEN = "queen", "Queen"
        TWO_BEDS = "two_beds", "Two beds"

    class MealPreference(models.TextChoices):
        """The airline special-meal requests, not a diet description.

        Free-form detail ("no shellfish, mild nut allergy") stays in
        ``dietary_notes``; this is the box a booking form actually has.
        """

        VEGETARIAN = "vegetarian", "Vegetarian"
        VEGAN = "vegan", "Vegan"
        KOSHER = "kosher", "Kosher"
        HALAL = "halal", "Halal"
        GLUTEN_FREE = "gluten_free", "Gluten-free"
        DIABETIC = "diabetic", "Diabetic"
        CHILD = "child", "Child"

    seat_preference = models.CharField(max_length=10, choices=Seat.choices, blank=True)
    cabin_preference = models.CharField(max_length=20, choices=Cabin.choices, blank=True)
    bed_preference = models.CharField(max_length=10, choices=Bed.choices, blank=True)
    meal_preference = models.CharField(
        max_length=20,
        choices=MealPreference.choices,
        blank=True,
        help_text="The airline special-meal request. Details go in dietary notes.",
    )

    # -- identity documents: private to the person and staff -----------------
    known_traveler_number = models.CharField(
        max_length=25,
        blank=True,
        help_text="TSA PreCheck / Global Entry / NEXUS number.",
    )
    redress_number = models.CharField(max_length=13, blank=True)
    passport_number = models.CharField(max_length=20, blank=True)
    passport_expires = models.DateField(
        null=True,
        blank=True,
        help_text="Many countries require six months left on arrival.",
    )

    #: Values only the person themselves and staff may see. Rewards membership
    #: numbers are private too, as a whole model (see ``RewardsMembership``).
    #: Stored in plaintext, like confirmation numbers — see docs/architecture/README.md.
    SENSITIVE_FIELDS = (
        "known_traveler_number",
        "redress_number",
        "passport_number",
        "passport_expires",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def is_private_to(self, user):
        """Whether ``user`` may see this traveler's private profile data.

        The one rule: the person whose account is linked, or staff. Not
        co-travelers and not trip editors — being on a trip, or able to edit
        it, says nothing about being allowed someone's passport number. An
        inactive account sees nothing, matching ``Trip.capabilities_for``.
        """
        if user is None or not user.is_authenticated or not user.is_active:
            return False
        if user.is_staff or user.is_superuser:
            return True
        return self.user_id is not None and self.user_id == user.pk


class RewardsMembership(models.Model):
    """One loyalty program a traveler belongs to.

    A model rather than fields on ``Traveler`` because a person has several —
    an airline, a hotel chain, a rail card — and each has its own number, tier
    and expiry. ``CASCADE``: a membership means nothing without its person.

    The member number is private (see ``Traveler.is_private_to``), so
    ``__str__`` never includes it: it is what the admin writes into
    ``LogEntry.object_repr`` and what a formset row shows as its summary.
    """

    class Kind(models.TextChoices):
        AIRLINE = "airline", "Airline"
        HOTEL = "hotel", "Hotel"
        RAIL = "rail", "Rail"
        CAR_RENTAL = "car_rental", "Car rental"
        CREDIT_CARD = "credit_card", "Credit card"
        OTHER = "other", "Other"

    traveler = models.ForeignKey(Traveler, on_delete=models.CASCADE, related_name="memberships")
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.AIRLINE)
    # The program in the site's catalogue, when it's there (site roadmap R11: the one membership
    # model). ``program`` keeps the name either way, so a typed-in program still works.
    catalogue_program = models.ForeignKey(
        "rewards.RewardsProgram",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="trip_memberships",
        verbose_name="from the catalogue",
    )
    program = models.CharField(max_length=120, help_text="e.g. Delta SkyMiles")
    member_number = models.CharField(max_length=40)
    tier = models.CharField(max_length=60, blank=True, help_text="e.g. Gold")
    expires = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["kind", "program"]
        constraints = [
            models.UniqueConstraint(
                fields=["traveler", "program"],
                name="unique_membership_per_program",
                violation_error_message="This traveler already has that program.",
            )
        ]

    def __str__(self):
        return f"{self.program} ({self.tier})" if self.tier else self.program

    @property
    def masked_number(self):
        """The last four characters, for anywhere a summary needs a hint."""
        tail = self.member_number[-4:]
        return f"••••{tail}" if tail else ""


class Trip(models.Model):
    """One planned trip. The root of every other model in this app."""

    class Budget(models.TextChoices):
        BUDGET = "budget", "Budget"
        MODERATE = "moderate", "Moderate"
        PREMIUM = "premium", "Premium"
        LUXURY = "luxury", "Luxury"

    class Structure(models.TextChoices):
        GUIDED = "guided", "Guided"
        SEMI_GUIDED = "semi_guided", "Semi-guided"
        SELF_DIRECTED = "self_directed", "Self-directed"

    class Status(models.TextChoices):
        STARTING = "starting", "Starting"
        FLESHING_OUT = "fleshing_out", "Planning"
        CONFIRMING = "confirming", "Confirming"
        READY_TO_GO = "ready_to_go", "Ready to go"

    name = models.CharField(max_length=200)
    destination = models.CharField(max_length=200, blank=True)
    # The catalogue cities the trip visits (several for a multi-city trip). The free-text
    # destination above stays for display and the public title; cities are never public.
    cities = models.ManyToManyField(
        City, related_name="trips", blank=True, help_text="Cities from our catalogue that this trip visits"
    )
    # Shared photo album (media_app.MediaAlbum), made on the first upload. Everyone who can
    # see the trip sees it; never in the public view.
    album = models.OneToOneField(
        "media_app.MediaAlbum", on_delete=models.SET_NULL, null=True, blank=True, related_name="trip", editable=False
    )
    # The booklet's cover picture, chosen by an editor (uploaded in Settings, or picked on Photos);
    # always one of the album's photos. Separate from the album's own cover, which is simply the
    # first photo and shows in My adventures.
    cover_photo = models.ForeignKey(
        "media_app.Media", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", editable=False
    )
    start_date = models.DateField()
    end_date = models.DateField()
    travelers = models.ManyToManyField(
        Traveler,
        related_name="trips",
        blank=True,
    )
    budget = models.CharField(
        max_length=16,
        choices=Budget.choices,
        blank=True,
    )
    structure = models.CharField(
        max_length=16,
        choices=Structure.choices,
        blank=True,
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.STARTING,
    )
    notes = models.TextField(blank=True)
    # The currency the trip's costs are thought of in (edit-by-day plan E4): first in every currency
    # choice on the trip's forms, beside the places' local ones. Filled from the creator's preferred
    # currency when a trip is created without one (``save``).
    home_currency = models.CharField(max_length=3, help_text="The currency you think in for this trip, e.g. USD.")
    # Daily food per person (budget-estimates B2): the plan's Food line for meals nobody priced; days marked
    # meals_included are skipped.
    food_allowance = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="daily food",
        help_text="Per person per day, for meals you haven't priced.",
    )
    food_allowance_currency = models.CharField(max_length=3, blank=True, verbose_name="daily food currency")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_trips",
        editable=False,
        help_text="Set when the trip is created in the app. Left blank for trips authored in the admin.",
    )
    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        db_index=True,
        help_text="Set when the trip is deleted. A deleted trip is hidden everywhere but is never removed, so it can be restored.",
    )
    public_token = models.UUIDField(
        null=True,
        blank=True,
        editable=False,
        db_index=True,
        unique=True,
        help_text="Unguessable key for the public, non-detailed view of this trip. Blank means no public page exists — clearing it revokes the link without touching the trip.",
    )

    objects = TripQuerySet.as_manager()

    class Meta:
        ordering = ["-start_date", "name"]
        indexes = [models.Index(fields=["start_date"])]

    def save(self, *args, **kwargs):
        if not self.home_currency:
            preferred = ""
            if self.created_by_id:
                from django.apps import apps

                AccountSettings = apps.get_model("accounts", "AccountSettings")
                preferred = (
                    AccountSettings.objects.filter(user_id=self.created_by_id)
                    .values_list("preferred_currency", flat=True)
                    .first()
                    or ""
                )
            self.home_currency = (preferred or "USD").upper()
        else:
            self.home_currency = self.home_currency.upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name

    @property
    def is_deleted(self):
        return self.deleted_at is not None

    def soft_delete(self):
        """Hide this trip. Nothing is removed, so this is reversible.

        Deliberately not a ``delete()``: a trip owns its days, sections, meals,
        confirmations and contacts, and a hard delete would take all of that
        with it on a single misclick with no way back. The one case where a
        true delete is wanted is a trip that was created in error, and that is
        rare enough to be worth doing deliberately in the admin.
        """
        if self.deleted_at is None:
            self.deleted_at = django_timezone.now()
            self.save(update_fields=["deleted_at", "updated_at"])

    def restore(self):
        """Undo ``soft_delete``."""
        if self.deleted_at is not None:
            self.deleted_at = None
            self.save(update_fields=["deleted_at", "updated_at"])

    @property
    def nights(self):
        return max((self.end_date - self.start_date).days, 0)

    # -- the public view ----------------------------------------------------
    #
    # The public page is a *different shape* of the same trip, not the same page
    # with fields left out. See ``trips/public.py`` for the allowlist and
    # ``templates/public_trip.html`` for what renders it.

    @property
    def public_title(self):
        """A name safe to show anyone: destination and dates, never travellers.

        ``Trip.name`` embeds the travellers — "James & Regan — Taos" — so it
        cannot head a public page even though it is the obvious choice. Derived
        rather than stored, because a second title is a second thing to forget to
        update, and a stale one would be published rather than merely wrong.

        Falls back through destination, then the date range, then a generic
        label: a trip with neither destination nor dates still needs a heading
        that is not an empty element.
        """
        destination = (self.destination or "").strip()
        if destination:
            return f"{destination} · {self.public_dates}"
        return self.public_dates

    @property
    def public_dates(self):
        """The date range, or the single date for a one-day trip.

        Built from ``strftime`` rather than ``date_format`` because these are
        headings, not localised prose, and the rest of this module formats dates
        the same way (see ``format_local_date``). ``%-d`` is glibc's
        "no zero padding", which this project's platforms all are.
        """
        start, end = self.start_date, self.end_date
        if start == end:
            return start.strftime("%B %-d, %Y")
        if start.year != end.year:  # December 28, 2026 – January 3, 2027
            return f"{start.strftime('%B %-d, %Y')} – {end.strftime('%B %-d, %Y')}"
        if start.month != end.month:  # September 17 – October 3, 2027
            return f"{start.strftime('%B %-d')} – {end.strftime('%B %-d, %Y')}"
        return f"{start.strftime('%B %-d')} – {end.strftime('%-d, %Y')}"  # March 1 – 8, 2027

    # ---- photos -----------------------------------------------------------------
    def photos(self):
        """The album's photos in order (AlbumMedia rows with their Media), or none."""
        if not self.album_id:
            from apps.media_app.models import AlbumMedia

            return AlbumMedia.objects.none()
        return self.album.items()

    def add_photos(self, files, user):
        """Store uploaded images in the trip's album (made on first use); the first photo
        becomes the cover. Scaled down like every upload; HEIC is stored as JPEG."""
        from apps.core.utils.images import shrink_image
        from apps.media_app.forms import MAX_PICTURE_SIDE
        from apps.media_app.models import Media, MediaAlbum
        from apps.media_app.quota import check, size_of

        if not files:
            return []
        check(user, size_of(files))  # the storage limit, before anything is saved (R15)
        if self.album_id is None:
            self.album = MediaAlbum.objects.create(
                user=self.created_by or user, title=f"{self.name} photos"[:200], privacy="private"
            )
            self.save(update_fields=["album"])
        media = []
        for f in files:
            m = Media(
                file=shrink_image(f, MAX_PICTURE_SIDE) or f,
                uploaded_by=user,
                media_type="image",
                title=self.name[:200],
                alt_text=self.name[:200],
                content_object=self,
                privacy="private",
            )
            m.save()
            media.append(m)
        return self.album.add(media)

    def remove_photo(self, media):
        """Delete a photo; if it was the cover, the next photo becomes the cover."""
        media.delete()
        if self.album_id:
            self.album.ensure_cover()

    def enable_public(self):
        """Mint a public token, and return it.

        Idempotent: an existing token is kept rather than rotated, so opening
        this twice does not quietly break a link somebody has already shared.
        Rotating is a deliberate ``rotate_public_token`` call.
        """
        if self.pk is not None and self.public_token is not None:
            return self.public_token
        self.public_token = uuid.uuid4()
        self.save(update_fields=["public_token", "updated_at"])
        return self.public_token

    def rotate_public_token(self):
        """Replace the token, invalidating every link already shared."""
        self.public_token = uuid.uuid4()
        self.save(update_fields=["public_token", "updated_at"])
        return self.public_token

    def revoke_public(self):
        """Remove the public page. The trip itself is untouched.

        Clearing the field rather than deleting a row: revoking is a decision
        about sharing, not about the trip, and it must not be able to take
        anything else with it.
        """
        if self.public_token is not None:
            self.public_token = None
            self.save(update_fields=["public_token", "updated_at"])

    @property
    def is_ready(self):
        return self.status == self.Status.READY_TO_GO

    @property
    def is_completed(self):
        """The trip is over: its last day is before today (in the active time zone).

        Derived from the dates, never stored, so a trip finishes on its own without
        anyone remembering to mark it. Like ``status`` it is a label, not an access check.
        """
        return self.end_date is not None and self.end_date < django_timezone.localdate()

    @property
    def countdown(self):
        """ "In 12 days" / "Tomorrow" / "Starts today" / "Underway" for the trip list, from the
        dates in the active time zone; empty once the trip is over or without a start date."""
        if not self.start_date or self.is_completed:
            return ""
        days = (self.start_date - django_timezone.localdate()).days
        if days < 0:
            return "Underway"
        return {0: "Starts today", 1: "Tomorrow"}.get(days, f"In {days} days")

    @property
    def badge(self):
        """(label, css class) for the status badge: Completed once the trip is over,
        otherwise the planning stage (Ready to go is green, earlier stages amber)."""
        if self.is_completed:
            return "Completed", "badge-done"
        return self.get_status_display(), "badge-ready" if self.is_ready else "badge-draft"

    @property
    def outstanding_booking_tasks(self):
        """Count of booking tasks not yet ticked off.

        Prefers the ``outstanding_task_count`` annotation that TripAdmin adds,
        so the changelist does not fire a query per row. Falls back to a count
        on an unsaved instance to something harmless rather than an error.
        """
        annotated = getattr(self, "outstanding_task_count", None)
        if annotated is not None:
            return annotated
        if self.pk is None:
            return 0
        return self.booking_tasks.filter(done=False).count()

    # -- access ------------------------------------------------------------
    #
    # ``Trip.status`` is not consulted anywhere below, on purpose. It is a
    # planning label, and gating reads on it would mean a trip in progress
    # became unreadable to the very people putting it together.

    def capabilities_for(self, user):
        """Which actions ``user`` may take on this trip, as a set of strings.

        The single place the rule lives; ``can`` is the boolean form. Actions
        are ``view``, ``comment``, ``edit``, ``invite``, ``delete``, ``restore``
        and ``manage``.

        Read access needs a grant on this trip; what else is allowed comes from
        that grant's ``role`` (viewer < commentor < editor), so the same person
        can edit one trip and only read another. ``delete`` needs an editor
        grant *and* ownership — being the ``created_by`` of the trip —
        so an editor who was handed someone else's trip cannot remove it.
        ``invite`` (editors) is the People page: invite people, change roles and
        remove people, never above the actor's own role and never the trip's
        creator (``apps/trips/people.py``). ``restore`` and ``manage`` (the
        admin's grant editing) stay staff-only: a deleted trip is invisible to
        everyone, so there is no self-service path back.

        A trip authored in the admin has no ``created_by``, so nobody but staff
        can delete it. That is the right default: those trips were curated, and
        the person who curated them is staff.
        """
        if user is None or not user.is_authenticated or not user.is_active:
            return set()
        if user.is_staff or user.is_superuser:
            return {"view", "comment", "book", "edit", "invite", "delete", "restore", "manage"}  # no query
        return self.capabilities_and_grant(user)[0]

    def capabilities_and_grant(self, user):
        """``(capabilities, grant values or None)`` in the one query ``capabilities_for`` makes;
        the grant values are ``{"role", "notify_changes"}`` (the trip page's mute switch, R7)."""
        if user is None or not user.is_authenticated or not user.is_active:
            return set(), None
        grant = self.grants.filter(user=user).values("role", "notify_changes").first()
        if user.is_staff or user.is_superuser:
            return {"view", "comment", "book", "edit", "invite", "delete", "restore", "manage"}, grant
        role = grant["role"] if grant else None
        return role_capabilities(role, owns=self.created_by_id == user.pk), grant

    def can(self, user, action):
        """Whether ``user`` may perform ``action`` on this trip."""
        return action in self.capabilities_for(user)

    def visible_to(self, user):
        return "view" in self.capabilities_for(user)


class TransportLeg(models.Model):
    """One hop between two places: a flight, a train, a drive, a walk.

    This started life as ``Flight`` and was renamed when the Europe draft
    turned out to be train-heavy. Keeping transport in its own model — rather
    than as a ``Section`` JSON payload — is what makes a whole-model redaction
    possible later for the public view, and what lets a leg be rendered
    generically instead of per-day.

    ``mode`` is the discriminator. ``operator`` and ``service_number`` are
    deliberately mode-neutral names — an airline and a flight number for a
    plane, a rail company and a service number for a train, a hire company for
    a rental car. They were ``airline`` / ``flight_number`` until migration
    ``0011``, which renamed the columns and kept the rows, so a train leg no
    longer has two air-specific columns it simply leaves blank. Both stay
    ``blank=True`` and neither is part of what identifies a leg: a leg is its
    origin, destination and times.

    Times are stored in UTC (``USE_TZ`` is on) and converted to the local
    time of each endpoint for display. ``origin_timezone`` and
    ``destination_timezone`` are IANA names — ``America/Denver``, not ``MST`` —
    so that daylight saving is handled automatically. Leave either blank and
    that endpoint simply renders in UTC.
    """

    class Mode(models.TextChoices):
        """How you get from origin to destination."""

        PLANE = "plane", "Flight"
        TRAIN = "train", "Train"
        POV = "pov", "Private vehicle"
        RENTAL_CAR = "rental_car", "Rental car"
        TAXI = "taxi", "Taxi"
        WALKING = "walking", "Walking"
        OTHER = "other", "Other"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="transport")
    # Default rather than required: every row that exists today is a flight, so
    # existing data stays correct without a data migration.
    mode = models.CharField(max_length=12, choices=Mode.choices, default=Mode.PLANE)
    operator = models.CharField(
        max_length=120,
        blank=True,
        help_text="Airline, rail company, or hire company — whatever carries you",
    )
    service_number = models.CharField(
        max_length=20,
        blank=True,
        help_text="Flight number, train service number, or booking reference",
    )
    # Booking references are Confirmations linked to the leg (``confirmation_links``); the
    # inline confirmation_number was moved there by trips 0023 and dropped in 0024.
    # IATA codes for a plane, but a train leg has stations and a drive has
    # towns, so this is sized for whatever the mode needs rather than 3 chars.
    origin = models.CharField(max_length=120, blank=True, help_text="Airport code, station, or town")
    destination = models.CharField(max_length=120, blank=True, help_text="Airport code, station, or town")
    # Optional catalogue cities for the two ends, so the trip map can draw the leg (the
    # free-text origin/destination above stay for airport codes and station names).
    origin_city = models.ForeignKey(
        City,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="departing_legs",
        verbose_name="from city",
        help_text="Catalogue city it leaves from (draws the leg on the trip map)",
    )
    destination_city = models.ForeignKey(
        City,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="arriving_legs",
        verbose_name="to city",
        help_text="Catalogue city it arrives in",
    )
    origin_timezone = models.CharField(
        max_length=64,
        blank=True,
        validators=[validate_timezone_name],
        help_text="IANA name for the origin, e.g. America/New_York",
    )
    destination_timezone = models.CharField(
        max_length=64,
        blank=True,
        validators=[validate_timezone_name],
        help_text="IANA name for the destination, e.g. America/Denver",
    )
    # The day it happens. Set from the local departure when there is one; on its own for a
    # *planned* leg whose times aren't known yet (an itinerary that only says "~45 min").
    date = models.DateField(null=True, blank=True)
    # Blank while planned (``is_planned``); never invented : no invented times.
    departure_at = models.DateTimeField(null=True, blank=True)
    arrival_at = models.DateTimeField(null=True, blank=True)
    # Confirmations attached to this leg (``ConfirmationLink``, like comments); the relation
    # also deletes the links with the leg.
    # Contacts and info notes linked to this (ItemLink, U4); deleted with it.
    linked_refs = GenericRelation(
        "ItemLink", content_type_field="target_type", object_id_field="target_id", related_query_name="leg_target"
    )
    confirmation_links = GenericRelation("ConfirmationLink", related_query_name="leg")
    # To-dos covering this leg (``TaskLink``, booking-todos K1); deleted with it, the to-do stays.
    task_links = GenericRelation("TaskLink", related_query_name="leg")
    # Booking-todos K2: nothing to book (a walk-up train, a free museum): never in To book / Not booked yet.
    no_booking = models.BooleanField(
        default=False,
        verbose_name="No booking needed",
        help_text="e.g. a walk-up train or a free entry: it then never shows as to book.",
    )
    # Where on its day the leg is shown: a ``travel`` section of the day whose date is
    # ``date`` (checked in clean(), cleared by save() if the date moves). No section = the
    # day's automatic "Getting around" block. There is no day FK: the date decides.
    section = models.ForeignKey("Section", on_delete=models.SET_NULL, null=True, blank=True, related_name="legs")
    # Rough door-to-door time while planned ("~45 min"); a scheduled leg has its real duration.
    est_duration = models.DurationField(null=True, blank=True, verbose_name="rough duration")
    # Sequence among same-day legs without times (Butzbach→Frankfurt before Frankfurt→Augsburg).
    order = models.PositiveSmallIntegerField(default=0)
    cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    currency = models.CharField(max_length=3, default="USD")
    # What the cost means (budget-estimates B1; apps/trips/costs.py): blank = the kind's default (costs.DEFAULT).
    cost_basis = models.CharField(max_length=12, blank=True, choices=Basis.choices, verbose_name="cost is")
    cost_people = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name="people",
        help_text="How many it's for, when not everyone on the day.",
    )
    notes = models.TextField(blank=True)

    # In an option of a "choose one" group (day-first plan P4): counts only once it's chosen.
    option = models.ForeignKey("Option", null=True, blank=True, on_delete=models.SET_NULL, related_name="legs")
    # Who added it, so a travel agent can change only their own (travel-agent plan TA3). Blank on
    # anything added before, or outside a request.
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False, related_name="+"
    )

    class Meta:
        ordering = ["trip", "date", models.F("departure_at").asc(nulls_last=True), "order", "id"]
        verbose_name_plural = "transport legs"

    @property
    def is_planned(self):
        """No booked time yet: only a date (and maybe a rough duration in the notes)."""
        return self.departure_at is None

    @property
    def stage(self):
        """Derived, never stored: "booked" (has a confirmation), else "scheduled" (times),
        else "planned" (a day only). Reads ``confirmation_list`` when the view attached it
        (the trip page, no query); otherwise asks the database."""
        attached = getattr(self, "confirmation_list", None)
        booked = bool(attached) if attached is not None else (self.pk is not None and self.confirmation_links.exists())
        if booked:
            return "booked"
        return "planned" if self.departure_at is None else "scheduled"

    @property
    def est_duration_str(self):
        """The rough duration as "~45 min" / "~2 h 30 min" (empty when unknown)."""
        if not self.est_duration:
            return ""
        minutes = int(self.est_duration.total_seconds() // 60)
        hours, minutes = divmod(minutes, 60)
        if hours and minutes:
            return f"~{hours} h {minutes} min"
        return f"~{hours} h" if hours else f"~{minutes} min"

    @property
    def travel_time(self):
        """The real duration when scheduled, else the rough one (None if neither)."""
        return self.duration if self.departure_at is not None else self.est_duration

    def day_for(self, days_by_date):
        """The trip's Day on this leg's date, from a ``{date: Day}`` map (no query)."""
        return days_by_date.get(self.date)

    def _section_fits(self, section):
        return (
            section is not None
            and section.section_type == Section.Type.TRAVEL
            and section.day.trip_id == self.trip_id
            and section.day.date == self.date
        )

    def clean(self):
        super().clean()
        if self.section_id:
            section = Section.objects.select_related("day").filter(pk=self.section_id).first()
            if not self._section_fits(section):
                raise ValidationError({"section": "Choose a travel section of this leg's day."})

    def save(self, *args, **kwargs):
        # The date follows the local departure whenever there is one.
        local = self.departure_local
        changed = []
        if local is not None:
            self.date = local.date()
            changed.append("date")
        # A placement that no longer fits (date moved, section changed type) is cleared, so the
        # leg falls back to its day's automatic block instead of vanishing.
        if self.section_id:
            section = Section.objects.select_related("day").filter(pk=self.section_id).first()
            if not self._section_fits(section):
                self.section = None
                changed.append("section")
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = list(set(kwargs["update_fields"]) | set(changed))
        super().save(*args, **kwargs)

    def __str__(self):
        number = f" {self.service_number}" if self.service_number else ""
        return f"{self.origin} to {self.destination}{number}".strip()

    def _local(self, value, zone_name):
        return localize(value, zone_name)

    @property
    def departure_local(self):
        """Departure as an aware datetime in the origin's local time."""
        return self._local(self.departure_at, self.origin_timezone)

    @property
    def arrival_local(self):
        """Arrival as an aware datetime in the destination's local time."""
        return self._local(self.arrival_at, self.destination_timezone)

    @property
    def departure_local_str(self):
        """Departure time only, e.g. ``6:00 PM EST``."""
        return format_local_time(self.departure_at, self.origin_timezone)

    @property
    def arrival_local_str(self):
        """Arrival time only, e.g. ``4:30 PM MST``."""
        return format_local_time(self.arrival_at, self.destination_timezone)

    @property
    def departure_local_date(self):
        """Departure's local *date*, e.g. ``Thu, Jan 15``.

        Separate from the time because a leg can depart on one local
        calendar day and arrive on the next.
        """
        return format_local_date(self.departure_at, self.origin_timezone)

    @property
    def arrival_local_date(self):
        """Arrival's local *date*, e.g. ``Thu, Jan 15``."""
        return format_local_date(self.arrival_at, self.destination_timezone)

    @property
    def departs_on_a_different_day(self):
        """True when arrival lands on a later local day than departure."""
        departure = self.departure_local
        arrival = self.arrival_local
        if departure is None or arrival is None:
            return False
        return departure.date() != arrival.date()

    @property
    def duration(self):
        """Elapsed time in ``timedelta``, or ``None`` if arrival is missing."""
        if self.departure_at is None or self.arrival_at is None:
            return None
        return self.arrival_at - self.departure_at

    @property
    def duration_str(self):
        """A short human duration, e.g. ``7h 15m`` or ``1d 3h``.

        The raw ``duration`` is a ``timedelta``, which Django renders as
        ``7:15:00`` — fine for a machine, useless on an itinerary card.
        """
        delta = self.duration
        if delta is None:
            return ""
        total_minutes = int(delta.total_seconds() // 60)
        days, remainder = divmod(total_minutes, 24 * 60)
        hours, minutes = divmod(remainder, 60)
        parts = []
        if days:
            parts.append(f"{days}d")
        if hours:
            parts.append(f"{hours}h")
        if minutes:
            parts.append(f"{minutes}m")
        return " ".join(parts)


class Lodging(models.Model):
    """A place to stay for part or all of a trip."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="lodging")
    # Contacts and info notes linked to this (ItemLink, U4); deleted with it.
    linked_refs = GenericRelation(
        "ItemLink", content_type_field="target_type", object_id_field="target_id", related_query_name="stay_target"
    )
    confirmation_links = GenericRelation("ConfirmationLink", related_query_name="stay")
    task_links = GenericRelation("TaskLink", related_query_name="stay")  # to-dos covering it (K1)
    # Booking-todos K2: nothing to book (a walk-up train, a free museum): never in To book / Not booked yet.
    no_booking = models.BooleanField(
        default=False,
        verbose_name="No booking needed",
        help_text="e.g. a walk-up train or a free entry: it then never shows as to book.",
    )
    name = models.CharField(max_length=200)
    address = models.TextField(blank=True)
    # Booking references: ``confirmation_links`` (moved from an inline field by trips 0023/0024).
    check_in = models.DateField()
    check_out = models.DateField()
    nightly_rate = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )
    currency = models.CharField(max_length=3, default="USD")
    # What the cost means (budget-estimates B1; apps/trips/costs.py): blank = the kind's default (costs.DEFAULT).
    cost_basis = models.CharField(max_length=12, blank=True, choices=Basis.choices, verbose_name="cost is")
    cost_people = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name="people",
        help_text="How many it's for, when not everyone on the day.",
    )
    rooms = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)], help_text="For a price per room per night."
    )
    notes = models.TextField(blank=True)
    # Where it is, for the trip map (a stay is a private booking, never a catalogue POI).
    # The coordinates come from the address (``locate``) or are typed in; the city is the
    # fallback pin.
    city = models.ForeignKey(
        City,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stays",
        help_text="Catalogue city it's in (the map pin if the address can't be found)",
    )
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Filled in from the address; correct it if the pin is off",
    )
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    geocoded_address = models.TextField(
        blank=True, editable=False, help_text="The address last looked up (found or not), so it isn't looked up again"
    )

    # In an option of a "choose one" group (day-first plan P4): counts only once it's chosen.
    option = models.ForeignKey("Option", null=True, blank=True, on_delete=models.SET_NULL, related_name="stays")
    # Who added it, so a travel agent can change only their own (travel-agent plan TA3). Blank on
    # anything added before, or outside a request.
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False, related_name="+"
    )

    class Meta:
        ordering = ["check_in"]
        verbose_name_plural = "lodging"

    def __str__(self):
        return self.name

    @property
    def nights(self):
        return max((self.check_out - self.check_in).days, 0)

    def locate(self, address_changed=False, coordinates_edited=False):
        """Fill in the coordinates from the address (apps.core.geocoding), without saving.

        A changed address clears coordinates that weren't typed in alongside it; then an
        address with no coordinates that hasn't been looked up yet is looked up once, then
        as "name, address" if that finds nothing (a failed lookup isn't retried until the
        address changes). Called by the stay forms,
        never on a plain save, so imports and fixtures don't call the network."""
        if address_changed and not coordinates_edited:
            self.latitude = self.longitude = None
        address = (self.address or "").strip()
        if address and self.latitude is None and address != self.geocoded_address:
            from apps.core.geocoding import geocode

            found = geocode(address)
            if not found and self.name.strip():
                # A vague address ("Butzbach Old Town") often finds the hotel by name; wait a
                # second first, as the lookup service asks.
                import time

                time.sleep(1)
                found = geocode(f"{self.name.strip()}, {address}")
            self.geocoded_address = address
            if found:
                self.latitude, self.longitude = found

    def fill_day_cities(self):
        """Give the trip's days this stay covers (check-in up to, not including, check-out)
        its city, where a day has none: a best guess at where you spend those days, which
        day trips correct by hand. Never overwrites a day's
        city; brings the trip's cities up to date (``trip_cities.sync``). Returns how
        many days changed. Called by the stay forms and ``geocode_stays --fill-days``."""
        if not self.city_id or not self.trip_id:
            return 0
        changed = Day.objects.filter(
            trip_id=self.trip_id, city__isnull=True, date__gte=self.check_in, date__lt=self.check_out
        ).update(city_id=self.city_id)
        if changed:
            from .trip_cities import sync

            sync(self.trip)
        return changed

    @property
    def map_position(self):
        """(lat, lng) for the map: its own coordinates, else its city's centre, else None."""
        if self.latitude is not None and self.longitude is not None:
            return self.latitude, self.longitude
        if self.city_id:
            return self.city.latitude, self.city.longitude
        return None


class TripExpense(models.Model):
    """A cost on a trip: who paid it and who shares it (see ``trips.budget``).

    Visible to anyone who can see the trip; editors add and change them. Never
    part of the public view. Amounts stay in their own currency: totals and the
    settle-up are per currency, with no conversion.
    """

    class Category(models.TextChoices):
        FLIGHTS = "flights", "Flights"
        LODGING = "lodging", "Lodging"
        FOOD = "food", "Food & drink"
        ACTIVITIES = "activities", "Activities & tickets"
        TRANSPORT = "transport", "Local transport"
        OTHER = "other", "Other"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="expenses")
    day = models.ForeignKey("Day", on_delete=models.SET_NULL, null=True, blank=True, related_name="expenses")
    category = models.CharField(max_length=12, choices=Category.choices, default=Category.OTHER)
    description = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])
    currency = models.CharField(max_length=3, default="USD")
    spent_on = models.DateField(null=True, blank=True)
    paid_by = models.ForeignKey(Traveler, on_delete=models.PROTECT, related_name="expenses_paid")
    shared_with = models.ManyToManyField(
        Traveler,
        related_name="expenses_shared",
        blank=True,
        help_text="Who shares this cost. Leave empty to split it among everyone on the trip.",
    )
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", editable=False
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # What it paid for (budget-estimates B3), optional: a leg, stay, activity or meal, or a confirmation, of this
    # trip (``set_for`` checks); the Plan then shows it as paid on that row. Without it the cost counts in its
    # category only. SET_NULL by hand: a generic link, so a deleted item leaves a dangling id that reads as none.
    for_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    for_id = models.PositiveBigIntegerField(null=True, blank=True)
    paid_for = GenericForeignKey("for_type", "for_id")

    class Meta:
        db_table = "trip_expenses"
        ordering = ["spent_on", "created_at"]

    def __str__(self):
        return f"{self.description} ({self.amount} {self.currency})"

    #: What an expense can be for, by key (a confirmation as well as the items To book looks at, plus meals).
    FOR_KINDS = ("leg", "stay", "activity", "meal", "confirmation")

    @property
    def for_label(self):
        """What it paid for, in words ("GCH7JS", "Munich → Salzburg"), "" for none or a deleted item."""
        item = self.paid_for if self.for_type_id and self.for_id else None
        if item is None:
            return ""
        if type(item).__name__ == "Confirmation":
            return item.confirmation_number
        from .booking_tasks import label

        return item.name if type(item).__name__ == "Meal" else label(item)

    def set_for(self, item):
        """Point it at ``item`` (None clears it); the item must be a leg, stay, activity, meal or confirmation of
        this expense's trip, like ``ConfirmationLink.link``."""
        if item is None:
            self.for_type, self.for_id = None, None
            return
        if type(item).__name__ not in ("TransportLeg", "Lodging", "TripActivity", "Meal", "Confirmation"):
            raise ValueError("A cost is for a journey, stay, activity, meal or booking.")
        if item_trip_id(item) != self.trip_id:
            raise ValueError("That belongs to another trip.")
        self.for_type, self.for_id = ContentType.objects.get_for_model(type(item)), item.pk


class Day(models.Model):
    """One calendar day of a trip.

    A day may narrow who is on it. ``travelers`` blank means the whole trip is
    together, which is the common case and needs no per-day data; naming
    travelers means only those are on that day. This is what lets a trip record
    the two people who fly home early, or the group of four who take the
    optional day trip while two stay in town.
    """

    # Contacts and info notes linked to this (ItemLink, U4); deleted with it.
    linked_refs = GenericRelation(
        "ItemLink", content_type_field="target_type", object_id_field="target_id", related_query_name="day_target"
    )
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="days")
    day_number = models.PositiveSmallIntegerField()
    city = models.ForeignKey(
        City,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="trip_days",
        help_text="Where the day is spent (one of the trip's cities)",
    )
    date = models.DateField()
    theme = models.CharField(
        max_length=200,
        blank=True,
        help_text="One-line summary of the day",
    )
    meals_included = models.BooleanField(
        default=False,
        help_text="Meals are already covered by the trip price",
    )
    travelers = models.ManyToManyField(
        Traveler,
        related_name="days",
        blank=True,
        help_text=("Leave blank if the whole group is together. Set it only when this day splits the trip up."),
    )

    class Meta:
        ordering = ["trip", "day_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "day_number"],
                name="unique_day_number_per_trip",
            )
        ]

    def __str__(self):
        return f"Day {self.day_number}: {self.theme or self.date}"

    @property
    def is_split(self):
        """True when this day names its own roster instead of using the whole trip."""
        if self.pk is None:
            return False
        # `.exists()` always hits the database, even on a prefetched relation,
        # which would make a day changelist one query per row. Read the
        # prefetch cache directly when it is there.
        cache = getattr(self, "_prefetched_objects_cache", None)
        if cache is not None and "travelers" in cache:
            return bool(cache["travelers"])
        return self.travelers.exists()

    @property
    def roster(self):
        """The travelers actually on this day: its own roster, else the whole trip.

        Returns a queryset, so it composes in templates and views. Iterating
        days should prefetch ``travelers`` and ``trip__travelers``; without
        that this costs two queries per day.
        """
        if self.is_split:
            return self.travelers.all()
        return self.trip.travelers.all()

    @property
    def roster_summary(self):
        """Short human label: 'Whole trip' or 'Ada, Bo'."""
        if not self.is_split:
            return "Whole trip"
        return ", ".join(traveler.name for traveler in self.travelers.all())


class Section(models.Model):
    """An ordered content block within a day.

    See the module docstring for the expected ``content`` shape per
    ``section_type``. Structured presentation attributes stay relational so
    they remain queryable and sortable; only the payload is JSON.
    """

    class Type(models.TextChoices):
        LOGISTICS_TABLE = "logistics_table", "Logistics table"
        # "This day's legs go here": renders its TransportLegs (``section.legs``) as rows,
        # then leftover reference rows. Payload {"intro"?, "columns"?, "rows"?}.
        TRAVEL = "travel", "Travel"
        NOTE = "note", "Note"

    #: A note's tone → the callout style it is drawn with (on the page and in the booklet).
    NOTE_TONE_STYLES = {"tip": "info", "warning": "warning", "critical": "critical"}
    #: A note's tone → the icon it shows when it has none of its own ("" is a plain note).
    NOTE_ICONS = {"tip": "💡", "warning": "⚠", "critical": "❗", "": "📝"}

    # Contacts and info notes linked to this (ItemLink, U4); deleted with it.
    linked_refs = GenericRelation(
        "ItemLink", content_type_field="target_type", object_id_field="target_id", related_query_name="section_target"
    )
    confirmation_links = GenericRelation("ConfirmationLink", related_query_name="section")
    day = models.ForeignKey(Day, on_delete=models.CASCADE, related_name="sections")
    section_type = models.CharField(max_length=32, choices=Type.choices)
    title = models.CharField(max_length=200, blank=True)
    icon = models.CharField(max_length=32, blank=True)
    order = models.PositiveSmallIntegerField(default=0)
    content = models.JSONField(default=dict)
    # What this block is about in the catalogue (site roadmap R18), optional; limited to the
    # trip's cities by SectionForm. Shown as a link on the trip page, plain text in the booklet.
    poi = models.ForeignKey(
        POI, on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_sections", verbose_name="place"
    )
    activity = models.ForeignKey(
        "activities.Activity", on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_sections"
    )
    # A dated catalogue event (Oktoberfest 2027; catalogue-notes N4): its notes, its activity's and its venue's.
    event = models.ForeignKey(
        "events.Event", on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_sections"
    )

    # In an option of a "choose one" group (day-first plan P4): counts only once it's chosen.
    option = models.ForeignKey("Option", null=True, blank=True, on_delete=models.SET_NULL, related_name="sections")

    class Meta:
        ordering = ["day", "order", "id"]
        indexes = [models.Index(fields=["day", "order"])]

    def __str__(self):
        return self.title or self.get_section_type_display()

    @property
    def note_style(self):
        """A note's callout style ("info" / "warning" / "critical"), or "" for a plain note."""
        content = self.content if isinstance(self.content, dict) else {}
        return self.NOTE_TONE_STYLES.get(content.get("tone") or "", "")

    @property
    def display_icon(self):
        """The icon to show for this section: its own, else a note's default by tone.

        A note usually has no icon of its own — + Add and the importers make notes with a tone only — so
        without this the page shows a callout with nothing to tell a tip from a warning at a glance.
        Other section types keep their blank icon.
        """
        if self.icon:
            return self.icon
        if self.section_type != self.Type.NOTE:
            return ""
        content = self.content if isinstance(self.content, dict) else {}
        return self.NOTE_ICONS.get(content.get("tone") or "", self.NOTE_ICONS[""])

    def content_summary(self):
        """A short, type-appropriate label for the section list.

        One line, so the day page can show what each block actually is without
        rendering it. Deliberately not the same text the detail page shows: this
        is an identifier for a list row, not a preview of the content.

        Every branch tolerates a missing or wrong-typed key. `content` is a raw
        JSON blob written by importers, so a section may carry a shape this app
        does not know — and a summary line that raised would take down the whole
        day page rather than one cell of it.
        """
        content = self.content if isinstance(self.content, dict) else {}
        if self.section_type == self.Type.NOTE:
            paragraphs = [p for p in content.get("paragraphs") or [] if isinstance(p, str)]
            return " ".join(" ".join(paragraphs).split())[:90] or self.title[:90]
        if self.section_type == self.Type.LOGISTICS_TABLE:
            rows = content.get("rows")
            count = len(rows) if isinstance(rows, list) else 0
            return f"{count} row{'' if count == 1 else 's'}"
        if self.section_type == self.Type.TRAVEL:
            rows = content.get("rows")
            count = len(rows) if isinstance(rows, list) else 0
            legs = getattr(self, "placed_legs", None)
            legs = len(legs) if legs is not None else self.legs.count()
            parts = [f"{legs} leg{'' if legs == 1 else 's'}"]
            if count:
                parts.append(f"{count} reference row{'' if count == 1 else 's'}")
            return " · ".join(parts)
        return ""


class Meal(models.Model):
    """One restaurant or food stop on a given day."""

    class MealType(models.TextChoices):
        BREAKFAST = "breakfast", "Breakfast"
        LUNCH = "lunch", "Lunch"
        DINNER = "dinner", "Dinner"
        SNACK = "snack", "Snack"
        DRINKS = "drinks", "Drinks"

    class PriceRange(models.TextChoices):
        BUDGET = "$", "$"
        MODERATE = "$$", "$$"
        UPSCALE = "$$$", "$$$"
        FINE_DINING = "$$$$", "$$$$"

    # Contacts and info notes linked to this (ItemLink, U4); deleted with it.
    linked_refs = GenericRelation(
        "ItemLink", content_type_field="target_type", object_id_field="target_id", related_query_name="meal_target"
    )
    confirmation_links = GenericRelation("ConfirmationLink", related_query_name="meal")
    day = models.ForeignKey(Day, on_delete=models.CASCADE, related_name="meals")
    name = models.CharField(max_length=200)
    meal_type = models.CharField(max_length=16, choices=MealType.choices)
    cuisine = models.CharField(max_length=100, blank=True)
    price_range = models.CharField(
        max_length=8,
        choices=PriceRange.choices,
        blank=True,
    )
    why_recommended = models.TextField(blank=True)
    reservation_notes = models.TextField(
        blank=True,
        help_text="How to book, when to book, booking reference",
    )
    # A booked table's time, wall clock on the day (like activities). Set: the meal is in the
    # day's timeline; blank: it's a food idea. (Trip-page UX plan, U3.)
    reserved_time = models.TimeField(null=True, blank=True, verbose_name="reservation time")
    order = models.PositiveSmallIntegerField(default=0)
    # Its estimate (budget-estimates B1): a meal needn't be booked to have a cost; per person by default.
    est_cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="estimated cost",
    )
    currency = models.CharField(max_length=3, blank=True)
    # What the cost means (budget-estimates B1; apps/trips/costs.py): blank = the kind's default (costs.DEFAULT).
    cost_basis = models.CharField(max_length=12, blank=True, choices=Basis.choices, verbose_name="cost is")
    cost_people = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name="people",
        help_text="How many it's for, when not everyone on the day.",
    )
    # The restaurant in the catalogue, when it's a notable one (site roadmap R18); optional.
    poi = models.ForeignKey(
        POI, on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_meals", verbose_name="place"
    )

    # In an option of a "choose one" group (day-first plan P4): counts only once it's chosen.
    option = models.ForeignKey("Option", null=True, blank=True, on_delete=models.SET_NULL, related_name="meals")

    class Meta:
        ordering = ["day", "order", "id"]

    def __str__(self):
        return f"{self.name} ({self.get_meal_type_display()})"


class TripActivity(models.Model):
    """Something reserved or planned on a day that isn't travel, a stay or a meal: a tour, a
    timed entry, a ticket or pass, a table reservation, car hire. Confirmations attach to it
    like any item (``ConfirmationLink``); booking tasks may point at it. Shown on its day, in
    the PDF, never in the public view. (Named TripActivity: the catalogue has ``Activity``.)"""

    class Kind(models.TextChoices):
        TOUR = "tour", "Tour"
        ENTRY = "entry", "Timed entry"
        TICKET = "ticket", "Ticket or pass"
        TABLE = "table", "Table reservation"
        CAR_HIRE = "car_hire", "Car hire"
        OTHER = "other", "Other"

    #: Kinds that usually need booking ("Not booked yet" when nothing confirms them).
    BOOKABLE = (Kind.TOUR, Kind.ENTRY, Kind.TICKET, Kind.TABLE, Kind.CAR_HIRE)

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="activities")
    day = models.ForeignKey(Day, on_delete=models.CASCADE, related_name="activities")
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.TOUR)
    title = models.CharField(max_length=200)
    provider = models.CharField(max_length=120, blank=True)
    # Wall-clock times on the day, where it happens (no zone to convert: the day is local).
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    poi = models.ForeignKey(
        POI, on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_activities", verbose_name="place"
    )
    # A dated catalogue event this is a booking for (catalogue-notes N4).
    event = models.ForeignKey(
        "events.Event", on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_activities"
    )
    place_text = models.CharField(
        max_length=200, blank=True, verbose_name="place (typed)", help_text="When the place isn't in the catalogue."
    )
    # Who's going; blank = everyone on the day.
    travelers = models.ManyToManyField(Traveler, blank=True, related_name="trip_activities")
    est_cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="estimated cost",
    )
    currency = models.CharField(max_length=3, blank=True)
    # What the cost means (budget-estimates B1; apps/trips/costs.py): blank = the kind's default (costs.DEFAULT).
    cost_basis = models.CharField(max_length=12, blank=True, choices=Basis.choices, verbose_name="cost is")
    cost_people = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name="people",
        help_text="How many it's for, when not everyone on the day.",
    )
    notes = models.TextField(blank=True)
    order = models.PositiveSmallIntegerField(default=0)
    # Contacts and info notes linked to this (ItemLink, U4); deleted with it.
    linked_refs = GenericRelation(
        "ItemLink", content_type_field="target_type", object_id_field="target_id", related_query_name="activity_target"
    )
    confirmation_links = GenericRelation("ConfirmationLink", related_query_name="activity")
    task_links = GenericRelation("TaskLink", related_query_name="activity")  # to-dos covering it (K1)
    # Booking-todos K2: nothing to book (a walk-up train, a free museum): never in To book / Not booked yet.
    no_booking = models.BooleanField(
        default=False,
        verbose_name="No booking needed",
        help_text="e.g. a walk-up train or a free entry: it then never shows as to book.",
    )

    # In an option of a "choose one" group (day-first plan P4): counts only once it's chosen.
    option = models.ForeignKey("Option", null=True, blank=True, on_delete=models.SET_NULL, related_name="activities")

    class Meta:
        ordering = ["day", models.F("start_time").asc(nulls_last=True), "order", "id"]
        verbose_name = "activity"
        verbose_name_plural = "activities"

    def __str__(self):
        return self.title

    @property
    def place_name(self):
        return self.poi.name if self.poi_id else self.place_text

    @property
    def time_range(self):
        """ "2:00 PM – 3:15 PM", "2:00 PM", or "" (local to the day)."""

        def fmt(t):
            return t.strftime("%I:%M %p").lstrip("0") if t else ""

        if self.start_time and self.end_time:
            return f"{fmt(self.start_time)} – {fmt(self.end_time)}"
        return fmt(self.start_time)

    def clean(self):
        super().clean()
        if self.day_id and self.trip_id and self.day.trip_id != self.trip_id:
            raise ValidationError({"day": "Choose a day of this trip."})
        if self.start_time and self.end_time and self.end_time < self.start_time:
            raise ValidationError({"end_time": "Ends before it starts."})


class Confirmation(models.Model):
    """A booking reference, collected so it is all in one place.

    What it confirms is a set of ``ConfirmationLink`` rows, each pointing at one item of the
    trip (a leg, a stay, a day's section or a meal) the way a comment points at what it's
    about. One reference can cover several items (GCH7JS on four Delta legs) and an item can
    have several references (rooms booked separately). A confirmation with no links is
    "loose" (travel insurance, a rail pass).
    """

    trip = models.ForeignKey(
        Trip,
        on_delete=models.CASCADE,
        related_name="confirmations",
    )
    label = models.CharField(
        max_length=200,
        blank=True,
        help_text="What this is, e.g. 'Hotel' or 'Airport transfer'. Blank: described from what it covers.",
    )
    confirmation_number = models.CharField(max_length=60)
    provider = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    # Who's on this booking; blank = everyone on the items it covers.
    travelers = models.ManyToManyField("Traveler", blank=True, related_name="confirmations")
    url = models.URLField(blank=True, verbose_name="manage-booking link")
    booked_on = models.DateField(null=True, blank=True)
    # The booking's total (a PNR's price isn't split across its legs).
    cost = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0"))]
    )
    currency = models.CharField(max_length=3, blank=True)
    # Who added it, so a travel agent can change only their own (travel-agent plan TA3). Blank on
    # anything added before, or outside a request.
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False, related_name="+"
    )

    class Meta:
        ordering = ["label"]
        verbose_name_plural = "confirmations"

    def __str__(self):
        return f"{self.label or self.description()}: {self.confirmation_number}"

    # ---- what it covers ----------------------------------------------------------------
    def covered_items(self):
        """The items it's linked to, in date order. The trip page sets ``_items`` from its
        prefetches (``views._attach_confirmations``); otherwise each link loads its item."""
        items = getattr(self, "_items", None)
        if items is None:
            items = [link.item for link in self.links.all() if link.item is not None]

        def key(item):
            when = item_date(item)
            departs = getattr(item, "departure_at", None)
            return (
                when is None,
                when or date.min,
                CONFIRMABLE_ORDER.get(type(item).__name__, 9),
                departs is None,
                departs or datetime.min.replace(tzinfo=dt_timezone.utc),
                getattr(item, "order", 0),
                item.pk,
            )

        return sorted(items, key=key)

    @property
    def kind(self):
        """flight / train / stay / activity / meal / other, from what it covers (Quick
        reference groups). A day's plan section is an activity (a tour, a timed entry)."""
        items = self.covered_items()
        legs = [item for item in items if isinstance(item, TransportLeg)]
        if legs:
            modes = {leg.mode for leg in legs}
            if modes == {TransportLeg.Mode.PLANE}:
                return "flight"
            if modes == {TransportLeg.Mode.TRAIN}:
                return "train"
            return "other"
        for model, name in ((Lodging, "stay"), (TripActivity, "activity"), (Section, "activity"), (Meal, "meal")):
            if any(isinstance(item, model) for item in items):
                return name
        return "other"

    @property
    def first_date(self):
        for item in self.covered_items():
            if item_date(item):
                return item_date(item)
        return None

    def description(self):
        """What it covers, e.g. "BWI→ATL, ATL→ABQ · Sat Sep 12" (empty when loose)."""
        parts = [item_label(item) for item in self.covered_items()]
        if not parts:
            return ""
        when = self.first_date
        return ", ".join(parts) + (f" · {when:%a %b} {when.day}" if when else "")

    def link(self, item):
        """Attach ``item`` (once); it must belong to this confirmation's trip."""
        if item_trip_id(item) != self.trip_id:
            raise ValueError("A confirmation can only be linked to items of its own trip.")
        link, _created = ConfirmationLink.objects.get_or_create(
            confirmation=self, content_type=ContentType.objects.get_for_model(type(item)), object_id=item.pk
        )
        return link

    def unlink(self, item):
        ConfirmationLink.objects.filter(
            confirmation=self, content_type=ContentType.objects.get_for_model(type(item)), object_id=item.pk
        ).delete()

    @classmethod
    def for_item(cls, item):
        """The confirmations linked to ``item``."""
        return cls.objects.filter(
            links__content_type=ContentType.objects.get_for_model(type(item)), links__object_id=item.pk
        ).distinct()

    @classmethod
    def find_number(cls, trip, number):
        """The trip's confirmation with this number (trimmed, case-insensitive), or None."""
        key = " ".join((number or "").split()).casefold()
        if not key:
            return None
        return next(
            (
                c
                for c in cls.objects.filter(trip=trip).order_by("pk")
                if " ".join(c.confirmation_number.split()).casefold() == key
            ),
            None,
        )

    @classmethod
    def attach_number(cls, trip, number, item, provider="", label=""):
        """Link ``item`` to ``trip``'s confirmation with this number (trimmed, case-insensitive),
        creating it when there's none. Returns the confirmation, or None for a blank number.
        Used when adding a confirmation from an item and by the importers."""
        number = " ".join((number or "").split())
        if not number:
            return None
        confirmation = cls.find_number(trip, number)
        if confirmation is None:
            confirmation = cls.objects.create(
                trip=trip,
                confirmation_number=number,
                provider=(provider or "")[:120],
                label=(label or default_label(item))[:200],
            )
        confirmation.link(item)
        return confirmation


class ConfirmationLink(models.Model):
    """One item a confirmation covers: a leg, a stay, a day's section or a meal, attached
    with a ``GenericForeignKey`` like ``Comment``. Each item model has a ``GenericRelation``
    (``confirmation_links``) so deleting the item deletes its links."""

    confirmation = models.ForeignKey(Confirmation, on_delete=models.CASCADE, related_name="links")
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveBigIntegerField()
    item = GenericForeignKey("content_type", "object_id")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["confirmation", "content_type", "object_id"], name="confirmationlink_once_per_item"
            ),
        ]
        indexes = [models.Index(fields=["content_type", "object_id"])]

    def __str__(self):
        return f"{self.confirmation.confirmation_number} → {self.content_type.model} {self.object_id}"

    def clean(self):
        super().clean()
        item = self.item
        if item is None or type(item) not in CONFIRMABLE.values():
            raise ValidationError("A confirmation is linked to a leg, a stay, an activity, a day's section or a meal.")
        if item_trip_id(item) != self.confirmation.trip_id:
            raise ValidationError("That item belongs to another trip.")


def confirmation_file_path(instance, filename):
    """``trips/<trip>/<uuid>.<ext>`` in private storage: no names a stranger could guess or that
    say what's inside; the original name is kept on the row for downloads."""
    ext = os.path.splitext(filename)[1].lower()[:8] or ".bin"
    return f"trips/{instance.confirmation.trip_id}/{uuid.uuid4().hex}{ext}"


class ConfirmationFile(models.Model):
    """A ticket, boarding pass or booking document on a confirmation (site roadmap R5).

    Stored in ``private_storage`` (``PRIVATE_MEDIA_ROOT``, outside ``MEDIA_ROOT``, never served by
    nginx) and downloaded through ``trips:confirmation_file``, which checks the trip's ``view``.
    PDF, PNG or JPEG (HEIC arrives as JPEG; ``apps/trips/files.py`` checks the contents). Deleting
    the row, or its confirmation, deletes the stored file (``signals.delete_confirmation_file``).
    """

    confirmation = models.ForeignKey(Confirmation, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to=confirmation_file_path, storage=private_storage, max_length=200)
    original_name = models.CharField(max_length=200)
    content_type = models.CharField(max_length=60)
    size = models.PositiveIntegerField()
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "trips_confirmationfile"
        ordering = ["uploaded_at", "id"]

    def __str__(self):
        return f"{self.original_name} ({self.confirmation.confirmation_number})"

    @property
    def size_display(self):
        if self.size < 1024 * 1024:
            return f"{max(1, round(self.size / 1024))} KB"
        return f"{self.size / (1024 * 1024):.1f} MB"


# kind (URL part) -> model, for the item a confirmation can be linked to.
CONFIRMABLE = {
    "leg": TransportLeg,
    "stay": Lodging,
    "activity": TripActivity,
    "section": Section,
    "meal": Meal,
}
CONFIRMABLE_ORDER = {"TransportLeg": 0, "Lodging": 1, "TripActivity": 2, "Section": 3, "Meal": 4}
# kind -> model, for the items a to-do can cover (booking-todos K1: the kinds Not booked looks at).
TASKABLE = {
    "leg": TransportLeg,
    "stay": Lodging,
    "activity": TripActivity,
}
TASKABLE_ORDER = {"TransportLeg": 0, "Lodging": 1, "TripActivity": 2}


def confirmable_kind(item):
    return next((kind for kind, model in CONFIRMABLE.items() if type(item) is model), None)


def item_trip_id(item):
    return item.trip_id if hasattr(item, "trip_id") else item.day.trip_id


def item_date(item):
    """The day an item happens (a stay: its check-in)."""
    if isinstance(item, Day):
        return item.date
    if isinstance(item, TransportLeg):
        return item.date
    if isinstance(item, Lodging):
        return item.check_in
    return item.day.date if item.day_id else None


def item_label(item):
    if isinstance(item, Day):
        return f"Day {item.day_number}"
    if isinstance(item, TransportLeg):
        return f"{item.origin}→{item.destination}"
    if isinstance(item, Section):
        return item.title or item.content_summary() or item.get_section_type_display()
    if isinstance(item, TripActivity):
        return item.title
    return item.name


def default_label(item):
    if isinstance(item, TransportLeg):
        return f"{item.get_mode_display()} {item.origin}→{item.destination}"
    return item_label(item)


class Contact(models.Model):
    """A person or business the traveler may need to reach."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="contacts")
    name = models.CharField(max_length=200)
    role = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    url = models.URLField(blank=True, verbose_name="website")
    notes = models.TextField(blank=True)
    # The items it matters for (ItemLink, U4): it shows on them and their days.
    item_links = GenericRelation(
        "ItemLink", content_type_field="source_type", object_id_field="source_id", related_query_name="contact_source"
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def tel(self):
        """The phone number for a tel: link (spaces and punctuation other than + dropped)."""
        return "".join(ch for ch in self.phone if ch.isdigit() or ch == "+")


class TripInfo(models.Model):
    """Trip-wide know-how with a home in Reference (U4): Bayern Ticket rules, the Oktoberfest tent
    guide, taxis, currency. Linked to items (ItemLink) it also shows on them and their days."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="infos")
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True, help_text="Paragraphs separated by a blank line.")
    url = models.URLField(blank=True, verbose_name="link")
    order = models.PositiveSmallIntegerField(default=0)
    item_links = GenericRelation(
        "ItemLink", content_type_field="source_type", object_id_field="source_id", related_query_name="info_source"
    )

    class Meta:
        db_table = "trips_tripinfo"
        ordering = ["order", "title", "id"]
        verbose_name = "info note"

    def __str__(self):
        return self.title

    @property
    def paragraphs(self):
        return [p.strip() for p in self.body.replace("\r\n", "\n").split("\n\n") if p.strip()]


class ItemLink(models.Model):
    """A contact or info note (source) linked to an item of the same trip (target): a leg, stay,
    activity, meal, a day's section, or the day itself when nothing on it fits. The same shape
    as ConfirmationLink, with a generic key on both ends."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="item_links")
    source_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name="+")
    source_id = models.PositiveBigIntegerField()
    source = GenericForeignKey("source_type", "source_id")
    target_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name="+")
    target_id = models.PositiveBigIntegerField()
    target = GenericForeignKey("target_type", "target_id")

    class Meta:
        db_table = "trips_itemlink"
        constraints = [
            models.UniqueConstraint(
                fields=["source_type", "source_id", "target_type", "target_id"], name="itemlink_once"
            ),
        ]
        indexes = [
            models.Index(fields=["source_type", "source_id"]),
            models.Index(fields=["target_type", "target_id"]),
        ]

    def __str__(self):
        return f"{self.source} → {self.target}"

    @classmethod
    def link(cls, source, target):
        """Link ``source`` (a Contact or TripInfo) to ``target`` (a LINKABLE item); both must
        belong to the same trip. Once per pair."""
        if type(source) not in LINK_SOURCES.values() or type(target) not in LINKABLE.values():
            raise ValueError("Link a contact or info note to a leg, stay, activity, meal, section or day.")
        trip_id = source.trip_id
        if item_trip_id(target) != trip_id:
            raise ValueError("Both ends of a link must belong to the same trip.")
        link, _ = cls.objects.get_or_create(
            source_type=ContentType.objects.get_for_model(type(source)),
            source_id=source.pk,
            target_type=ContentType.objects.get_for_model(type(target)),
            target_id=target.pk,
            defaults={"trip_id": trip_id},
        )
        return link

    @classmethod
    def unlink(cls, source, target):
        cls.objects.filter(
            source_type=ContentType.objects.get_for_model(type(source)),
            source_id=source.pk,
            target_type=ContentType.objects.get_for_model(type(target)),
            target_id=target.pk,
        ).delete()


# kind (URL part) -> model, for both ends of an ItemLink.
LINK_SOURCES = {"contact": Contact, "info": TripInfo}
LINKABLE = {
    "leg": TransportLeg,
    "stay": Lodging,
    "activity": TripActivity,
    "meal": Meal,
    "section": Section,
    "day": Day,
}


class BookingTask(models.Model):
    """Something still to book or confirm for a trip (choosing is a "choose one" group on a day: the
    decision to-dos with options of trip-page UX U6 were retired in retire-decision-todos D2).

    Trips are documented at wildly different stages. A finished trip has
    everything confirmed and no tasks; a trip being planned is mostly tasks —
    "book the Gulmarg flights", "decide between these two hotels". Modelling
    that explicitly is what lets ``Trip.status`` mean something, because the
    outstanding list is the evidence for a trip not being ready yet.

    A task is deliberately allowed to be attached to nothing but a trip.
    Travel documents use booking tasks as a catch-all bucket, and early on
    there is nothing to hang them against. ``day`` and ``confirmation`` are
    therefore both optional, and both ``SET_NULL`` — deleting a day, or a
    confirmation after the fact, should drop the link rather than delete the
    task and the reasoning behind it.
    """

    class Priority(models.IntegerChoices):
        CRITICAL = 1, "Critical"
        HIGH = 2, "High"
        MEDIUM = 3, "Medium"
        LOW = 4, "Low"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="booking_tasks")
    day = models.ForeignKey(
        Day,
        on_delete=models.SET_NULL,
        related_name="booking_tasks",
        null=True,
        blank=True,
    )
    confirmation = models.ForeignKey(
        Confirmation,
        on_delete=models.SET_NULL,
        related_name="booking_tasks",
        null=True,
        blank=True,
    )
    # What the task covers (booking-todos K1): ``links`` (``TaskLink``), any number of legs, stays and
    # activities; it replaced the one-item ``leg`` / ``stay`` / ``activity`` FKs of Phase E.
    title = models.CharField(max_length=200)
    priority = models.IntegerField(choices=Priority.choices, default=Priority.MEDIUM)
    due = models.DateField(
        null=True,
        blank=True,
        help_text="Hard deadline, if there is one",
    )
    due_note = models.CharField(
        max_length=120,
        blank=True,
        help_text="Soft deadline or trigger, e.g. 'before Sept 24'",
    )
    notes = models.TextField(blank=True)
    done = models.BooleanField(default=False)
    order = models.PositiveIntegerField(
        default=0,
        help_text="Lower sorts first within a priority; leave at 0 unless you care",
    )

    class Meta:
        ordering = ["done", "priority", "order", "id"]
        verbose_name = "booking task"
        verbose_name_plural = "booking tasks"
        indexes = [models.Index(fields=["trip", "done"])]

    def __str__(self):
        return self.title

    #: Written into ``notes`` by "Not this one", so the suggestion for that item doesn't return.
    NOT_ABOUT = "Not about: "
    #: A to-do made from a catalogue note's lead time (catalogue-notes N3) remembers the note in its notes
    #: on a line like this; the line is hidden, and the note's "Book by" warning goes quiet.
    FROM_NOTE = "Catalogue note: "
    #: A "Change booking … to the new dates" to-do made by moving days (shift-and-reorder DR3) remembers each
    #: covered item's booked dates: "Booked for: leg-12 2027-09-18; stay-15 2027-09-18/2027-09-20" (hidden).
    BOOKED_FOR = "Booked for: "

    @property
    def visible_notes(self):
        """The notes without the "Not about: …" lines (those are for the suggestion only)."""
        return "\n".join(
            line
            for line in self.notes.splitlines()
            if not line.startswith((self.NOT_ABOUT, self.FROM_NOTE, self.BOOKED_FOR))
        ).strip()

    def booked_for(self):
        """{"leg-12": "2027-09-18", "stay-15": "2027-09-18/2027-09-20"} from the ``BOOKED_FOR`` line, else {}."""
        for line in self.notes.splitlines():
            if line.startswith(self.BOOKED_FOR):
                pairs = (part.strip().split(" ", 1) for part in line[len(self.BOOKED_FOR) :].split(";"))
                return {pair[0]: pair[1].strip() for pair in pairs if len(pair) == 2}
        return {}

    def note_ids(self):
        """The catalogue notes this to-do was made from (``FROM_NOTE`` lines)."""
        return {
            int(line[len(self.FROM_NOTE) :].strip())
            for line in self.notes.splitlines()
            if line.startswith(self.FROM_NOTE) and line[len(self.FROM_NOTE) :].strip().isdigit()
        }

    def dismissed(self):
        """Names of items this task was marked as not being about (lower case)."""
        return {
            line[len(self.NOT_ABOUT) :].strip().lower()
            for line in self.notes.splitlines()
            if line.startswith(self.NOT_ABOUT)
        }

    def link(self, item):
        """Cover ``item`` too (once); see ``TaskLink.link``."""
        return TaskLink.link(self, item)

    def unlink(self, item):
        TaskLink.objects.filter(
            task=self, content_type=ContentType.objects.get_for_model(type(item)), object_id=item.pk
        ).delete()

    def covered(self):
        """The items this to-do covers, in date order (queries; the trip page uses ``booking_tasks.attach``)."""
        items = [link.item for link in self.links.select_related("content_type") if link.item is not None]
        return sorted(
            items, key=lambda item: (item_date(item) or date.max, TASKABLE_ORDER[type(item).__name__], item.pk)
        )

    @classmethod
    def for_item(cls, item):
        """The to-dos covering ``item``."""
        return cls.objects.filter(
            links__content_type=ContentType.objects.get_for_model(type(item)), links__object_id=item.pk
        ).distinct()


class TaskLink(models.Model):
    """One item a to-do covers (booking-todos K1): a leg, a stay or a trip activity, attached with a
    ``GenericForeignKey`` like ``ConfirmationLink``, any number per to-do (a round trip, a connection, a
    hotel and its transfer). Each item model has a ``task_links`` ``GenericRelation``, so deleting the item
    deletes its links and keeps the to-do."""

    task = models.ForeignKey(BookingTask, on_delete=models.CASCADE, related_name="links")
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveBigIntegerField()
    item = GenericForeignKey("content_type", "object_id")

    class Meta:
        db_table = "trip_task_links"
        constraints = [
            models.UniqueConstraint(fields=["task", "content_type", "object_id"], name="tasklink_once_per_item"),
        ]
        indexes = [models.Index(fields=["content_type", "object_id"])]

    def __str__(self):
        return f"{self.task} → {self.content_type.model} {self.object_id}"

    def clean(self):
        super().clean()
        item = self.item
        if item is None or type(item) not in TASKABLE.values():
            raise ValidationError("A to-do covers legs, stays and activities.")
        if item_trip_id(item) != self.task.trip_id:
            raise ValidationError("That item belongs to another trip.")

    @classmethod
    def link(cls, task, item):
        """Link ``item`` to ``task`` once; the item must be a leg, stay or activity of the task's trip."""
        if type(item) not in TASKABLE.values():
            raise ValueError("A to-do covers legs, stays and activities.")
        if item_trip_id(item) != task.trip_id:
            raise ValueError("A to-do can only cover items of its own trip.")
        link, _created = cls.objects.get_or_create(
            task=task, content_type=ContentType.objects.get_for_model(type(item)), object_id=item.pk
        )
        return link


class OptionGroup(models.Model):
    """ "Choose one" on a day (day-first plan, P4): a dinner, an afternoon, a whole day or where to
    stay, with its ``Option``s. Travellers vote; an editor **picks** one (its items count as the day's,
    the others fold into Considered and can be reopened) or **splits** the group between travellers
    (P5: each option's ``travelers`` take it, and every option someone takes counts, as a track of the
    day). Picking never deletes. A stay group sits on its first night. Converted from "Choose
    your adventure" sections (``day_first``) and, until retire-decision-todos D2, decision to-dos."""

    class State(models.TextChoices):
        OPEN = "open", "Undecided"
        PICKED = "picked", "Picked"
        SPLIT = "split", "Split"

    class Kind(models.TextChoices):
        """What the choice is about (typed-choices T1): its options ask only for what's needed to compare."""

        ANY = "any", "Anything"
        STAY = "stay", "Stay"
        EAT = "eat", "Eat"
        DO = "do", "Do"
        TRAVEL = "travel", "Travel"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="option_groups")
    day = models.ForeignKey(Day, on_delete=models.CASCADE, related_name="option_groups")
    prompt = models.CharField(max_length=200, help_text="What's being decided: “Afternoon”, “Where to stay in Munich”.")
    notes = models.TextField(blank=True)
    start_time = models.TimeField(null=True, blank=True, help_text="Places it in the day's timeline.")
    order = models.PositiveSmallIntegerField(default=0)
    state = models.CharField(max_length=8, choices=State.choices, default=State.OPEN)
    # What it's about and the fields its options share (typed-choices T1); all optional.
    kind = models.CharField(
        max_length=8, choices=Kind.choices, default=Kind.ANY, verbose_name="what is this choice about?"
    )
    nights = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)], help_text="A stay: how many nights, from this day."
    )
    meal_type = models.CharField(
        max_length=16, blank=True, choices=[("", "---------")] + list(Meal.MealType.choices), verbose_name="meal"
    )
    end_time = models.TimeField(null=True, blank=True)
    mode = models.CharField(max_length=10, blank=True, choices=[("", "---------")] + list(TransportLeg.Mode.choices))
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "trips_optiongroup"
        ordering = ["start_time", "order", "id"]

    def __str__(self):
        return self.prompt

    def save(self, *args, **kwargs):
        # An open group has no chosen option: reopening (or undoing a pick) clears it.
        super().save(*args, **kwargs)
        if self.state == self.State.OPEN:
            self.options.filter(chosen=True).update(chosen=False)

    @property
    def is_open(self):
        return self.state == self.State.OPEN

    def summary(self):
        """ "Undecided", the pick or the split, for the history and the calendar."""
        if self.state == self.State.PICKED:
            chosen = self.options.filter(chosen=True).first()
            return f"picked {chosen.title}" if chosen else "picked"
        if self.state == self.State.SPLIT:
            tracks = [
                f"{', '.join(t.name for t in option.travelers.all())} → {option.title}"
                for option in self.options.prefetch_related("travelers")
                if option.travelers.all()
            ]
            return f"split: {'; '.join(tracks)}" if tracks else "split"
        return self.get_state_display().lower()

    def pick(self, option, user=None):
        """Choose ``option`` (one of this group's): its items count as the day's."""
        from django.utils import timezone as tz

        with transaction.atomic():
            self.options.exclude(pk=option.pk).filter(chosen=True).update(chosen=False)
            Option.objects.filter(pk=option.pk).update(chosen=True)
            self.state, self.decided_by, self.decided_at = self.State.PICKED, user, tz.now()
            self.save(update_fields=["state", "decided_by", "decided_at"])

    def split(self, tracks, user=None):
        """Send each option's travellers their own way (P5): ``tracks`` maps option → travellers (each
        traveller on one option; ``forms.SplitForm`` checks that everyone is placed). Options nobody
        takes are kept as Considered."""
        from django.utils import timezone as tz

        with transaction.atomic():
            self.options.filter(chosen=True).update(chosen=False)
            for option in self.options.all():
                option.travelers.set(tracks.get(option, []))
            self.state, self.decided_by, self.decided_at = self.State.SPLIT, user, tz.now()
            self.save(update_fields=["state", "decided_by", "decided_at"])

    def reopen(self):
        self.state, self.decided_by, self.decided_at = self.State.OPEN, None, None
        self.save(update_fields=["state", "decided_by", "decided_at"])


class Option(models.Model):
    """One choice in an ``OptionGroup``: a title, notes and an estimated cost, and the items made for it
    (legs, stays, activities, meals, notes with ``option`` set to it), which count only once it's
    chosen. ``travelers`` is who takes it when a group is split (P5).

    Typed choices (T1): the fields its group's ``kind`` asks for — a catalogue link (at most one of
    ``poi`` / ``activity`` / ``event`` / ``city``) or a typed ``place_text`` (stay, eat, do), a ``nights``
    override (stay; blank = the group's), ``from_text`` / ``to_text`` and a ``mode`` override (travel; blank =
    the group's). For a stay ``est_cost`` is
    per night (``own_cost`` multiplies); otherwise the total — unless ``cost_basis`` says otherwise (B1:
    ``costs``, with ``rooms`` and ``cost_people``). ``made`` is the item Pick created (T2)."""

    group = models.ForeignKey(OptionGroup, on_delete=models.CASCADE, related_name="options")
    title = models.CharField(max_length=200)
    notes = models.TextField(blank=True)
    url = models.URLField(blank=True, verbose_name="link")
    est_cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="estimated cost",
    )
    currency = models.CharField(max_length=3, blank=True)
    # What the cost means (budget-estimates B1; apps/trips/costs.py): blank = the kind's default (costs.DEFAULT).
    cost_basis = models.CharField(max_length=12, blank=True, choices=Basis.choices, verbose_name="cost is")
    cost_people = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name="people",
        help_text="How many it's for, when not everyone on the day.",
    )
    rooms = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)], help_text="For a price per room per night."
    )
    order = models.PositiveSmallIntegerField(default=0)
    chosen = models.BooleanField(default=False)
    travelers = models.ManyToManyField(Traveler, blank=True, related_name="options")
    poi = models.ForeignKey(
        POI, on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_options", verbose_name="place"
    )
    activity = models.ForeignKey(
        "activities.Activity", on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_options"
    )
    event = models.ForeignKey(
        "events.Event", on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_options"
    )
    city = models.ForeignKey(City, on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_options")
    place_text = models.CharField(max_length=200, blank=True, verbose_name="place or address (typed)")
    nights = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Only if it differs from the choice's (a 3-night minimum).",
    )
    from_text = models.CharField(max_length=120, blank=True, verbose_name="from")
    to_text = models.CharField(max_length=120, blank=True, verbose_name="to")
    mode = models.CharField(
        max_length=10,
        blank=True,
        choices=[("", "---------")] + list(TransportLeg.Mode.choices),
        help_text="Only if it differs from the choice's.",
    )
    made_type = models.ForeignKey(ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    made_id = models.PositiveBigIntegerField(null=True, blank=True)
    made = GenericForeignKey("made_type", "made_id")

    class Meta:
        db_table = "trips_option"
        ordering = ["order", "id"]
        constraints = [
            models.UniqueConstraint(fields=["group"], condition=Q(chosen=True), name="option_one_chosen"),
            models.CheckConstraint(
                condition=(
                    Q(city__isnull=True, poi__isnull=True, activity__isnull=True)
                    | Q(city__isnull=True, poi__isnull=True, event__isnull=True)
                    | Q(city__isnull=True, activity__isnull=True, event__isnull=True)
                    | Q(poi__isnull=True, activity__isnull=True, event__isnull=True)
                ),
                name="option_one_target",
            ),
        ]

    def __str__(self):
        return self.title

    @property
    def target(self):
        """The catalogue place, activity, event or city it's about, if any."""
        return self.poi or self.event or self.activity or self.city

    @property
    def place(self):
        """Where it is, as text: the catalogue item's name, else the typed place."""
        target = self.target
        return target.name if target is not None else self.place_text

    @property
    def stay_nights(self):
        """A stay option's nights: its own, else its choice's (None when neither says)."""
        return self.nights or self.group.nights

    def cost_estimate(self):
        """Its ``costs.Cost`` (budget-estimates B1): people from ``options.attach`` when it ran, else its own."""
        from .costs import estimate, people_for

        people = getattr(self, "_people", None)
        return estimate(self, trip=self.trip_for_cost(), people=people if people is not None else people_for(self))

    def trip_for_cost(self):
        """Its trip, for a blank currency's place (CU1): ``options.attach`` sets it, so the page pays no query."""
        trip = getattr(self, "_trip", None)
        return trip if trip is not None else self.group.trip

    @property
    def cost_currency(self):
        """Its currency: the stored one, else its place's (``currencies.currency_of``, CU1)."""
        from .currencies import currency_of

        return currency_of(self, self.trip_for_cost())

    @property
    def own_cost(self):
        """Its own estimate as a total (``costs``): a stay's nightly price × its nights (× 1 while nights are
        unknown, as before B1), per room or per person when its basis says so."""
        cost = self.cost_estimate()
        if cost is None:
            return None
        if cost.total is None and cost.basis == "night":
            return cost.amount
        return cost.total

    def _plain_cost(self):
        """True when the cost is on its kind's default basis with nothing set that B1 added: its line keeps the
        wording it had, so the booklet (and its snapshot) reads the same for existing options."""
        from .costs import DEFAULT, kind_of

        return self.cost_basis in ("", DEFAULT[kind_of(self)]) and not self.cost_people and not self.rooms

    def kind_line(self):
        """The one-line summary the choice's box and the booklet show for its kind (typed-choices T1):
        stay "EUR 95.00/night × 3 = EUR 285.00 · Maximilianstraße"; eat "Augustiner Bräustuben · EUR 40.00";
        do "Hacker-Festzelt · 11:00–16:00 · EUR 20.00"; travel "Train · Augsburg → Munich · EUR 12.00".
        A cost on another basis (B1) reads as ``costs``' line: "€95 per room per night × 3 rooms × 4 nights =
        €1,140 · €190 each (6)"."""
        group, parts = self.group, []
        priced = self.est_cost is not None
        currency = self.cost_currency if priced else ""

        def money(amount):
            return f"{currency} {amount:.2f}".strip()

        plain = self._plain_cost()
        cost_text = (money(self.est_cost) if plain else self.cost_estimate().line) if priced else ""
        if group.kind == OptionGroup.Kind.STAY:
            if priced and plain:
                nights = self.stay_nights
                parts.append(
                    f"{money(self.est_cost)}/night" + (f" × {nights} = {money(self.own_cost)}" if nights else "")
                )
            elif priced:
                parts.append(cost_text)
            elif self.stay_nights:
                parts.append(f"{self.stay_nights} night{'s' if self.stay_nights != 1 else ''}")
            if self.place:
                parts.append(self.place)
        elif group.kind == OptionGroup.Kind.EAT:
            parts += [p for p in (self.place, cost_text) if p]
        elif group.kind == OptionGroup.Kind.DO:
            when = "–".join(t.strftime("%H:%M") for t in (group.start_time, group.end_time) if t)
            parts += [p for p in (self.place, when, cost_text) if p]
        elif group.kind == OptionGroup.Kind.TRAVEL:
            route = " → ".join(p for p in (self.from_text, self.to_text) if p)
            mode = self.get_mode_display() if self.mode else (group.get_mode_display() if group.mode else "")
            parts += [p for p in (mode, route, cost_text) if p]
        return " · ".join(parts)


class TripIdea(models.Model):
    """Something someone would like to do on the trip, with no day yet (day-first plan, P6): on the
    trip's **Ideas shelf**, shared, with votes. Typed on the shelf, added from a catalogue page ("Add
    to a trip") or from a bucket-list goal (``BucketListItem.trip_idea`` points here; trips never
    reads bucket lists). An editor puts it on a day (an item of its kind, filled in from its catalogue
    link) or adds it as an option of a "choose one"; ``placed`` is that item or option, and while it
    is set the idea is off the shelf. Deleting what it became brings it back (``signals``)."""

    class Kind(models.TextChoices):
        TRAVEL = "travel", "Travel"
        STAY = "stay", "Stay"
        DO = "do", "Do"
        EAT = "eat", "Eat"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="ideas")
    title = models.CharField(max_length=200)
    notes = models.TextField(blank=True)
    city = models.ForeignKey(City, on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_ideas")
    poi = models.ForeignKey(
        POI, on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_ideas", verbose_name="place"
    )
    activity = models.ForeignKey(
        "activities.Activity", on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_ideas"
    )
    event = models.ForeignKey(
        "events.Event", on_delete=models.SET_NULL, null=True, blank=True, related_name="trip_ideas"
    )
    kind_hint = models.CharField(max_length=8, choices=Kind.choices, blank=True, verbose_name="kind")
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    placed_type = models.ForeignKey(ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    placed_id = models.PositiveBigIntegerField(null=True, blank=True)
    placed = GenericForeignKey("placed_type", "placed_id")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "trips_tripidea"
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(city__isnull=True, poi__isnull=True, activity__isnull=True)
                    | Q(city__isnull=True, poi__isnull=True, event__isnull=True)
                    | Q(city__isnull=True, activity__isnull=True, event__isnull=True)
                    | Q(poi__isnull=True, activity__isnull=True, event__isnull=True)
                ),
                name="tripidea_one_target",
            ),
        ]

    def __str__(self):
        return self.title

    TARGETS = ("event", "activity", "poi", "city")

    @property
    def target(self):
        """The catalogue city, place, activity or event it's about, if any."""
        return next((getattr(self, name) for name in self.TARGETS if getattr(self, f"{name}_id")), None)

    @property
    def target_kind(self):
        return next((name for name in self.TARGETS if getattr(self, f"{name}_id")), "")

    @property
    def target_url(self):
        """The catalogue page of what it's about ("" when it's only typed)."""
        from django.urls import reverse

        names = {
            "event": "events:event_detail",
            "activity": "activities:activity_detail",
            "poi": "locations:poi_detail",
            "city": "locations:city_detail",
        }
        target = self.target
        return reverse(names[self.target_kind], args=[target.slug]) if target is not None else ""

    @property
    def is_placed(self):
        return self.placed_id is not None

    @property
    def kind(self):
        """What it becomes on a day: its own kind, else from its catalogue link (an event, activity or
        place is something to do — a Food & drink place somewhere to eat), else a note."""
        if self.kind_hint:
            return self.kind_hint
        if self.poi_id and self.poi.poi_type_id == "food":
            return self.Kind.EAT
        if self.event_id or self.activity_id or self.poi_id:
            return self.Kind.DO
        return "note"

    def place_on(self, item):
        self.placed_type = ContentType.objects.get_for_model(item)
        self.placed_id = item.pk
        self.save(update_fields=["placed_type", "placed_id"])


class Vote(models.Model):
    """👍 on an option (P4) or an idea (P6): one per person, seen by everyone on the trip."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="trip_votes")
    option = models.ForeignKey(Option, on_delete=models.CASCADE, null=True, blank=True, related_name="votes")
    idea = models.ForeignKey(TripIdea, on_delete=models.CASCADE, null=True, blank=True, related_name="votes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "trips_vote"
        constraints = [
            models.UniqueConstraint(fields=["user", "option"], name="vote_once_per_option"),
            models.UniqueConstraint(fields=["user", "idea"], name="vote_once_per_idea"),
            models.CheckConstraint(condition=Q(option__isnull=True) ^ Q(idea__isnull=True), name="vote_one_target"),
        ]


def counts_q():
    """The "what counts" rule as a filter: an item outside any option, in a chosen one (P4), or in an
    option someone takes in a split group (P5) — ``options.counts`` is the same rule in Python."""
    taken = Option.travelers.through.objects.filter(option_id=OuterRef("option_id"))
    return (
        Q(option__isnull=True)
        | Q(option__chosen=True)
        | (Q(option__group__state=OptionGroup.State.SPLIT) & Q(Exists(taken)))
    )


class TidyDismissal(models.Model):
    """A content clean-up suggestion an editor said "Not this" to (trip-page UX plan, U7). The
    key is the suggestion's stable hash (``tidy.Suggestion.key``), so it doesn't come back."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="tidy_dismissals")
    key = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "trips_tidydismissal"
        constraints = [models.UniqueConstraint(fields=["trip", "key"], name="tidydismissal_once")]


class TripHiddenNote(models.Model):
    """A catalogue note an editor marked "Not for this trip" (catalogue-notes plan, N2): hidden on this
    trip's page and booklet, still in the catalogue and on other trips."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="hidden_notes")
    note = models.ForeignKey("catalogue_notes.CatalogueNote", on_delete=models.CASCADE, related_name="hidden_on")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "trips_hiddennote"
        constraints = [models.UniqueConstraint(fields=["trip", "note"], name="hiddennote_once")]


# --------------------------------------------------------------------------
# Comments
# --------------------------------------------------------------------------

# Content types a comment may be attached to, and the path from that object to
# its trip. The path is what makes a comment's access a *derived* fact: there is
# no way to store a comment whose reader cannot see the thing it is about.
#
# Kept as an explicit mapping rather than a getattr walk. A generic walk would
# quietly support any model with a `trip` attribute, which means a comment could
# be attached to something whose access rules nobody worked out; adding a type
# here should be a decision, not an accident.
COMMENT_TRIP_PATHS = {
    Trip: (),
    Day: ("trip",),
    Section: ("day", "trip"),
    BookingTask: ("trip",),
}

# URL name -> model, for the target part of a comment URL. The single list: the
# view's lookup, the reverse-URL helper and the grouping in the view all read
# from this rather than each holding their own copy. They have to agree, and
# they did not once — the grouping keyed off ``content_type.model`` (``bookingtask``)
# while the template asked for the URL name (``task``), so booking-task threads
# rendered nowhere and the two names looked interchangeable.
COMMENT_TARGET_KINDS = {
    "trip": Trip,
    "day": Day,
    "section": Section,
    "task": BookingTask,
}


def comment_kind(obj):
    """The URL name for ``obj``'s type, or ``None`` if it is not commentable.

    The inverse of looking a name up in ``COMMENT_TARGET_KINDS``, and lives next
    to it so the mapping is only ever extended in one place.
    """
    for kind, model in COMMENT_TARGET_KINDS.items():
        if type(obj) is model:
            return kind
    return None


def comment_trip(obj):
    """The trip ``obj`` belongs to, or ``None`` if it is not commentable.

    ``None`` means "not a supported target", which callers must treat as a
    refusal rather than as "a trip nobody can see" — the two are different and
    only one of them should be a 404.

    ``Trip`` maps to an empty path, not to ``("trip",)``: a trip has no
    ``trip`` attribute, so asking for one would return ``None`` and make every
    comment on a trip itself unreachable.
    """
    if obj is None:
        return None
    path = COMMENT_TRIP_PATHS.get(type(obj))
    if path is None:
        return None
    for attribute in path:
        obj = getattr(obj, attribute, None)
        if obj is None:
            return None
    return obj


class CommentQuerySet(models.QuerySet):
    def for_target(self, obj):
        """Comments on one object, oldest first."""
        if obj is None:
            return self.none()
        return self.filter(
            content_type=ContentType.objects.get_for_model(obj),
            object_id=obj.pk,
        )

    def annotate_editable(self, user):
        """Add ``can_edit`` to each row for template use.

        ``Comment.can_edit`` is a method, and a template cannot call it with an
        argument, so rendering a thread would mean reaching for ``request.user``
        in the view and looping. Annotating keeps the decision in one place —
        the same rule ``can_edit`` uses — without the loop.

        Inactive accounts get nothing, matching the model method rather than
        being trusted with whatever role rows they still have.
        """
        if user is None or not user.is_authenticated or not user.is_active:
            return self.annotate(can_edit=Value(False, output_field=BooleanField()))
        # Staff can edit anything, which is an unconditional True rather than a
        # condition — hence `pk__isnull=False` on a field that is always the
        # primary key and never null. `Case` takes `When` objects, not bare `Q`s,
        # so the condition has to be wrapped.
        condition = Q(author_id=user.pk)
        if user.is_staff or user.is_superuser:
            condition = Q(pk__isnull=False)
        return self.annotate(
            can_edit=Case(
                When(condition, then=Value(True)),
                default=Value(False),
                output_field=BooleanField(),
            )
        )


class Comment(models.Model):
    """One comment on a trip, a day, a section or a booking task.

    Flat, and attached with a ``GenericForeignKey``; see the module docstring for
    why neither is a foreign key to ``Trip``.

    Commenting is the only capability that does not need the target to be
    *editable*. A viewer with the ``commentor`` role has nothing to add on a
    read-only page, and asking them to become an editor to say "I can't do the
    8am hike" would make the role ladder mean less than it does.

    Deleting a comment is a hard delete, unlike a trip or a day. A comment is
    conversational and nothing else references it, so there is nothing to lose
    by removing it — keeping a tombstone would preserve the fact that someone
    said something, which is a different product than the one being built.
    """

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,  # notes on a shared trip stay, as "A former member" (R13)
        null=True,
        blank=True,
        related_name="trip_comments",
    )
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    # `PositiveBigIntegerField`, not `PositiveIntegerField`: every model here
    # defaults to `BigAutoField`, so a 32-bit column would be narrower than the
    # ids it has to hold. Harmless at trip-sized ids and wrong in principle, and
    # the migration is far cheaper to fix before it ships than after.
    object_id = models.PositiveBigIntegerField()
    content_object = GenericForeignKey("content_type", "object_id")
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    edited_at = models.DateTimeField(null=True, blank=True)

    objects = CommentQuerySet.as_manager()

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["content_type", "object_id", "created_at"])]

    def __str__(self):
        return f"{self.author_name}: {self.body[:40]}"

    @property
    def author_name(self):
        """The author's name, or "A former member" once the account is deleted (site roadmap R13)."""
        if self.author_id is None:
            return "A former member"
        return self.author.get_full_name() or self.author.get_username()

    def trip(self):
        """The trip this comment is about, or ``None`` if unattached.

        ``None`` covers a comment whose target has since been deleted: a
        ``GenericForeignKey`` has no cascading delete of its own, so the row
        survives with an ``object_id`` pointing at nothing. Callers must not
        treat that as permission to show it anywhere.
        """
        return comment_trip(self.content_object)

    def can_edit(self, user):
        """Whether ``user`` may edit or delete this comment.

        Own comment, or staff. Not an editor of the trip — being able to change
        the plan does not make someone's remark about it yours to rewrite.
        """
        if user is None or not user.is_authenticated or not user.is_active:
            return False
        if user.is_staff or user.is_superuser:
            return True
        return self.author_id == user.pk

    def save(self, *args, **kwargs):
        if self.body is not None:
            self.body = self.body.strip()
        return super().save(*args, **kwargs)


# --------------------------------------------------------------------------
# Access control
# --------------------------------------------------------------------------
#
# ``TripGrant`` is the access axis: one row per (trip, user), carrying the
# role that person has on *that* trip (viewer < commentor < editor). Roles were
# app-wide (``accounts.UserRole``) in the itinerary project and moved onto the
# grant here, because this site has self-registration and one person can be an
# editor of their own trip and only a reader of somebody else's.
#
# ``accounts.UserRole`` now holds only ``creator``: an app-wide "may create
# trips" flag, granted by staff. It says nothing about any existing trip.
#
# Neither is ``Trip.travelers``. "Regan is on the trip" and "Regan can read the
# trip" are unrelated facts: a trip can have six travelers and one reader, and a
# public view needs to drop the names without dropping the trip.
#
# Neither is ``Trip.status`` either. Status records how far planning has got; it
# is a label shown to people who already have access, never a gate. This is why
# ``visible_to`` does not mention it.


def can_create_trip(user):
    """Whether ``user`` may author a new trip.

    Every active (so email-verified) account may, unless staff blocked it for abuse
    (``User.trip_creation_blocked``, site roadmap R14). The staff-granted ``creator`` role
    that used to be required is no longer checked; staff and superusers always may.
    """
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    if user.is_staff or user.is_superuser:
        return True
    return not getattr(user, "trip_creation_blocked", False)


class TripRole(models.TextChoices):
    """What a grant lets its holder do on one trip, weakest to strongest.

    A stronger role implies the ones below it: an editor can also comment and
    read. Editors may also invite (``invite``). Deleting additionally needs
    ownership (``Trip.created_by``), and ``restore`` / ``manage`` stay
    staff-only — see ``Trip.capabilities_for``.
    """

    VIEWER = "viewer", "Viewer"
    COMMENTOR = "commentor", "Commentor"
    EDITOR = "editor", "Editor"
    # Not on the ladder: a travel agent let in to handle bookings (travel-agent plan TA3). It comes
    # only from a request, so it's never offered on the People page or an invite.
    AGENT = "agent", "Travel agent"


INVITE_ROLE_CHOICES = [(role.value, role.label) for role in (TripRole.VIEWER, TripRole.COMMENTOR, TripRole.EDITOR)]

TRIP_ROLE_RANK = {TripRole.VIEWER: 0, TripRole.COMMENTOR: 1, TripRole.EDITOR: 2}


def role_capabilities(role, owns=False):
    """The non-staff capability set for a grant ``role`` (``None``: no grant).

    The one place the per-role rule lives: ``Trip.capabilities_for`` calls it
    with the role it looked up, and the trip list calls it with roles fetched
    for the whole page in one query.
    """
    if role is None:
        return set()
    if role == TripRole.AGENT:
        return {"view", "comment", "book"}
    rank = TRIP_ROLE_RANK[role]
    allowed = {"view"}
    if rank >= TRIP_ROLE_RANK[TripRole.COMMENTOR]:
        allowed.add("comment")
    if rank >= TRIP_ROLE_RANK[TripRole.EDITOR]:
        allowed.add("edit")
        allowed.add("book")  # add journeys, stays and confirmations; editors can do all that too
        allowed.add("invite")  # the People page: invite, change roles, remove (site roadmap R1)
        if owns:
            allowed.add("delete")
    return allowed


def can_change_item(capabilities, user, item):
    """May ``user`` edit or delete this journey, stay or confirmation? Editors any; a holder of
    "book" alone only what they added."""
    if "edit" in capabilities:
        return True
    return "book" in capabilities and item.added_by_id is not None and item.added_by_id == user.pk


class TripGrant(models.Model):
    """Permission for one user to reach one trip, and what they may do there.

    ``role`` is per trip (see ``TripRole``): the same account can edit one trip
    and only read another. A private trip should not be readable by every
    account that exists, so no grant means no access at all.

    The grant is one row, so revoking access is deleting the row and leaves
    nothing half-revoked; changing what someone may do is changing ``role``. ``granted_by`` records who let the person in,
    which is worth keeping on a private trip carrying confirmation numbers.
    """

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="grants")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="trip_grants",
    )
    role = models.CharField(
        max_length=16,
        choices=TripRole.choices,
        default=TripRole.VIEWER,
        help_text="What this person may do on this trip.",
    )
    granted_at = models.DateTimeField(auto_now_add=True)
    # Emails about changes to this trip (site roadmap R7): the daily digest and urgent time
    # changes. Turned off from the trip page's ⋯ menu.
    notify_changes = models.BooleanField(default=True)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="+",
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ["trip", "user"]
        verbose_name = "trip grant"
        verbose_name_plural = "trip grants"
        constraints = [
            models.UniqueConstraint(fields=["trip", "user"], name="unique_trip_grant"),
        ]

    def __str__(self):
        return f"{self.user} → {self.trip} ({self.get_role_display()})"


INVITE_DAYS = 14  # how long an invite link works; Resend starts a fresh period (site roadmap R1)


def new_invite_token():
    import secrets

    return secrets.token_urlsafe(32)


class TripInvite(models.Model):
    """An editor's invitation to a trip for an email address with no account yet (site roadmap R1).

    The email gets a single-use link (``trips:invite_accept``); any signed-in account may accept it
    (a forwarded invite works), which creates or raises that account's ``TripGrant``. An address that
    already has an account is never invited: the People page grants it at once. One open invite
    per trip and address (``tripinvite_one_open``: not accepted and not cancelled — an expired one
    still counts, and inviting again renews it).
    """

    class State(models.TextChoices):
        OPEN = "open", "Open"
        EXPIRED = "expired", "Expired"
        ACCEPTED = "accepted", "Accepted"
        CANCELLED = "cancelled", "Cancelled"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="invites")
    email = models.EmailField()
    role = models.CharField(max_length=16, choices=INVITE_ROLE_CHOICES, default=TripRole.VIEWER)
    token = models.CharField(max_length=64, unique=True, default=new_invite_token, editable=False)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(default=django_timezone.now)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "trips_tripinvite"
        ordering = ["-sent_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "email"],
                name="tripinvite_one_open",
                condition=Q(accepted_at__isnull=True, revoked_at__isnull=True),
            ),
        ]

    def __str__(self):
        return f"{self.email} → {self.trip} ({self.get_role_display()}, {self.state})"

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        if self.expires_at is None:
            self.expires_at = (self.sent_at or django_timezone.now()) + timedelta(days=INVITE_DAYS)
        super().save(*args, **kwargs)

    @property
    def state(self):
        if self.accepted_at:
            return self.State.ACCEPTED
        if self.revoked_at:
            return self.State.CANCELLED
        if self.expires_at <= django_timezone.now():
            return self.State.EXPIRED
        return self.State.OPEN

    @property
    def is_open(self):
        return self.state == self.State.OPEN

    def renew(self):
        """Resend: a new link (the old one stops working) good for another ``INVITE_DAYS``."""
        self.token = new_invite_token()
        self.sent_at = django_timezone.now()
        self.expires_at = self.sent_at + timedelta(days=INVITE_DAYS)


class TripCalendarToken(models.Model):
    """One person's private calendar-feed link for one trip (site roadmap R4).

    Calendar apps can't log in, so the token in ``/trips/calendar/<token>.ics`` is the key. The feed
    re-checks the owner's access on every fetch: a reset token (``revoked_at``), an inactive account
    or a lost grant is a 404. One live token per trip + person (``tripcalendartoken_one_live``).
    """

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="calendar_tokens")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="trip_calendar_tokens")
    token = models.CharField(max_length=64, unique=True, default=new_invite_token, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "trips_tripcalendartoken"
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "user"], name="tripcalendartoken_one_live", condition=Q(revoked_at__isnull=True)
            ),
        ]

    def __str__(self):
        return f"Calendar: {self.user} → {self.trip}{' (reset)' if self.revoked_at else ''}"

    @classmethod
    def for_user(cls, trip, user):
        """The live token, made on first use."""
        token = cls.objects.filter(trip=trip, user=user, revoked_at=None).first()
        return token or cls.objects.create(trip=trip, user=user)

    def reset(self):
        """Stop this link and return a new one."""
        self.revoked_at = django_timezone.now()
        self.save(update_fields=["revoked_at"])
        return TripCalendarToken.objects.create(trip=self.trip, user=self.user)


class TripChange(models.Model):
    """One change to a trip's plan, for the change digest (site roadmap R7) and history (R8).

    Written by ``apps/trips/changes.py`` (signals on legs, stays, activities, meals, sections, days,
    confirmations, their links and files) with a readable ``summary``; ``actor`` is whoever was
    signed in (None for scripts). ``digest_sent_at`` marks it as included in a daily digest, so
    a late or repeated run never sends it twice.
    """

    class Kind(models.TextChoices):
        ADDED = "added", "Added"
        CHANGED = "changed", "Changed"
        REMOVED = "removed", "Removed"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="changes")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    when = models.DateTimeField(default=django_timezone.now, db_index=True)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    item_type = models.CharField(max_length=32, blank=True)
    item_id = models.PositiveBigIntegerField(null=True, blank=True)
    summary = models.CharField(max_length=500)
    digest_sent_at = models.DateTimeField(null=True, blank=True)
    # History and undo (R8). The day it's about, for the history's day filter; and what undo
    # needs: {"before": {...}, "after": {...}} for a change, a snapshot for a removal
    # (``changes.snapshot``).
    day = models.ForeignKey("Day", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    before = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)

    class Meta:
        db_table = "trips_tripchange"
        ordering = ["when", "id"]
        indexes = [models.Index(fields=["digest_sent_at", "trip"], name="tripchange_pending")]

    def __str__(self):
        return f"{self.trip}: {self.summary}"


class Checklist(models.Model):
    """A list to tick off before or on a trip: packing, documents, before you go (site roadmap R9).

    Items are ``ChecklistItem``; a per-person item is ticked once per traveller on the trip
    (``ChecklistTick``). Shown in Reference on the trip page and in the booklet; edited from Edit
    trip; anyone with ``comment`` ticks. Never public. ``apps/trips/checklists.py`` holds the
    starter templates (markdown files in ``apps/trips/checklists/``).
    """

    class Kind(models.TextChoices):
        PACKING = "packing", "Packing"
        DOCUMENTS = "documents", "Documents"
        BEFORE = "before", "Before you go"
        OTHER = "other", "Other"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="checklists")
    title = models.CharField(max_length=200)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.OTHER)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = "trips_checklist"
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.title} ({self.trip})"


class ChecklistItem(models.Model):
    """One line of a checklist. ``per_person``: ticked per traveller ("Passport — James ✓ Regan ☐");
    otherwise once for everyone (``done_at`` / ``done_by``)."""

    checklist = models.ForeignKey(Checklist, on_delete=models.CASCADE, related_name="items")
    text = models.CharField(max_length=300)
    per_person = models.BooleanField(default=False, verbose_name="each person")
    order = models.PositiveSmallIntegerField(default=0)
    done_at = models.DateTimeField(null=True, blank=True)
    done_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        db_table = "trips_checklistitem"
        ordering = ["order", "id"]

    def __str__(self):
        return self.text


class ChecklistTick(models.Model):
    """One traveller has done a per-person item."""

    item = models.ForeignKey(ChecklistItem, on_delete=models.CASCADE, related_name="ticks")
    traveler = models.ForeignKey(Traveler, on_delete=models.CASCADE, related_name="checklist_ticks")
    ticked_at = models.DateTimeField(default=django_timezone.now)
    ticked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        db_table = "trips_checklisttick"
        constraints = [models.UniqueConstraint(fields=["item", "traveler"], name="checklisttick_once")]


class TripRate(models.Model):
    """An exchange rate an editor set for one trip (site roadmap R10): 1 ``from_currency`` =
    ``rate`` ``to_currency``. Wins over the ECB rate on that trip's budget and estimates, in both
    directions (``apps.core.rates.convert``)."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="rates")
    from_currency = models.CharField(max_length=3)
    to_currency = models.CharField(max_length=3)
    rate = models.DecimalField(max_digits=18, decimal_places=8, validators=[MinValueValidator(Decimal("0.00000001"))])

    class Meta:
        db_table = "trips_triprate"
        constraints = [
            models.UniqueConstraint(fields=["trip", "from_currency", "to_currency"], name="triprate_once_per_pair")
        ]

    def __str__(self):
        return f"1 {self.from_currency} = {self.rate} {self.to_currency}"

    def save(self, *args, **kwargs):
        self.from_currency, self.to_currency = self.from_currency.upper(), self.to_currency.upper()
        super().save(*args, **kwargs)
