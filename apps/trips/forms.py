"""Admin forms that encode rules the raw model fields cannot.

``TransportLegAdminForm`` accepts times the way a traveler thinks about them.
Leg times are stored in UTC, but nobody plans a trip in UTC, so the form takes
a *local* wall-clock time plus an IANA zone and derives the UTC value on save.

The conversion is deliberately forgiving about input format (people type
``1/15/2026 6:00 PM``, ``2026-01-15 18:00``, or ``2026-01-15T18:00:00Z``) but
strict about the thing that actually matters: a value carrying an explicit
offset is trusted as-is and never re-converted.

``DayAdminForm`` guards a per-day roster from naming someone who is not on the
trip — see the class docstring.
"""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfoNotFoundError, available_timezones

from django import forms
from django.core.exceptions import EmptyResultSet
from django.db import models
from django.db.models import Case, Q, Value, When
from django.forms.formsets import formset_factory
from django.forms.models import inlineformset_factory
from django.utils import timezone as django_timezone

from apps.core.widgets import CurrencySelect, DateInput, TimeInput
from apps.locations.models import POI, City
from apps.locations.widgets import CitySearchInput, CitySearchMultiple
from apps.media_app.forms import MAX_PICTURE_MB, PictureFormMixin

from . import currencies
from .models import (
    BookingTask,
    Comment,
    Confirmation,
    Contact,
    Day,
    ItemLink,
    Lodging,
    Meal,
    Option,
    OptionGroup,
    RewardsMembership,
    Section,
    TransportLeg,
    Traveler,
    Trip,
    TripActivity,
    TripExpense,
    TripIdea,
    TripInfo,
    TripRate,
    get_timezone,
    localize,
    validate_timezone_name,
)
from .services import traveller_circle, traveller_label

# Ordered: first match wins. The two 12-hour forms come last so a European
# 24-hour reading is never mistaken for one.
DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%m/%d/%Y %I:%M %p",
    "%m/%d/%Y %H:%M",
    "%d %b %Y %H:%M",
    "%Y-%m-%d %I:%M %p",
    "%Y-%m-%d %I:%M%p",
    "%m/%d/%Y, %I:%M %p",
    "%b %d, %Y %I:%M %p",
)


def _timezone_choices():
    """All IANA zone names for the dropdown.

    Sourced from the stdlib rather than Django because Django 6.1's
    ``get_fixed_timezones()`` no longer exists (and ``get_fixed_timezone()``
    now takes a numeric offset, not a name).
    """
    return [("", "---------")] + sorted((name, name) for name in available_timezones())


class LocalTimeField(forms.TimeField):
    """A local wall-clock time, parsed leniently.

    The browser sends ``10:00``. A full date-and-time is still accepted (older
    forms and scripts posted one), in which case a naive ``datetime`` comes back
    so its date can be kept; an explicit offset is trusted. The common case is a
    ``time``, combined with the form's date and the end's zone.
    """

    widget = TimeInput(styled=False)
    default_error_messages = {
        "invalid": "Enter a time, e.g. 6:00 PM.",
    }

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, (datetime, time)):
            return value
        text = str(value).strip()
        if not text:
            return None

        try:
            return time.fromisoformat(text)
        except ValueError:
            pass

        # A full datetime from an older form or a script: keep its date.
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            pass

        for fmt in DATETIME_FORMATS:
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
        for fmt in ("%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
            try:
                return datetime.strptime(text, fmt).time()
            except ValueError:
                continue
        raise forms.ValidationError(self.error_messages["invalid"], code="invalid")


class BlankOrderFallbackMixin:
    """Make an optional `order` fall back to the model default, not to NULL.

    Every model with an `order` column stores it NOT NULL with a default, and
    none of them are `blank=True`, so a plain `ModelForm` makes the field
    required and the reader has to type a sort number to add a meal.

    Setting `required = False` is only half the fix. A blank `<input
    type="number">` posts an *empty string* — that is what a browser does, every
    time, not just occasionally — and `forms.IntegerField` turns `""` into
    `None`, which `construct_instance` then writes straight through as NULL.
    The database rejects it and the save 500s.

    So the fallback is done explicitly here: a blank order becomes the model's
    own default, read from the field rather than hard-coded, so the two cannot
    drift apart.
    """

    order_field = "order"

    def clean(self):
        cleaned_data = super().clean()
        name = self.order_field
        if cleaned_data.get(name) is None:
            cleaned_data[name] = self._order_default()
        return cleaned_data

    def _order_default(self):
        model_field = self._meta.model._meta.get_field(self.order_field)
        return model_field.default if model_field.has_default() else 0


def validate_day_roster(trip, chosen):
    """Reject a day roster that names somebody who is not on the trip.

    ``Day.travelers`` is a multi-select, so nothing stops a day from claiming a
    traveler who is not on its trip. That is almost always a slip — picking a
    name off the wrong trip, or a traveler who was removed from the trip
    afterwards — and it leaves a day whose roster contradicting the trip it
    belongs to. Blank is always fine; that means the whole group is together.

    Shared by the admin form and the app's rather than written twice: a day that
    contradicts its trip is wrong in the admin and wrong on a web page, and two
    copies of this rule would eventually disagree about which.

    The app forms *also* narrow the choice list to the trip's own travelers, so
    a bad value is not selectable there at all. This stays as the backstop that
    catches a roster which was valid when saved and stopped being valid later.
    """
    if trip is None or not chosen:
        return
    on_trip = set(trip.travelers.values_list("pk", flat=True))
    strangers = sorted(traveler.name for traveler in chosen if traveler.pk not in on_trip)
    if strangers:
        raise forms.ValidationError(
            "Not on this trip: "
            + ", ".join(strangers)
            + ". Add them to the trip's travelers first, or clear the field "
            "if the whole group is together that day."
        )


def local_to_utc(naive_local, zone_name):
    """Attach ``zone_name`` to a naive datetime and convert to UTC.

    Returns ``None`` when the zone is unusable rather than assuming UTC, so a
    blank zone is caught by validation instead of being silently wrong.
    """
    zone = get_timezone(zone_name)
    if zone is None:
        return None
    return naive_local.replace(tzinfo=zone).astimezone(django_timezone.UTC)


#: Zones offered as autocomplete suggestions on the app's leg form. A short
#: list on purpose: the point is to save typing "America/Denver", not to replace
#: the full list. Any valid IANA name is still accepted, because these are the
#: zones people actually travel through, not an allowlist of all 486.
COMMON_ZONE_SUGGESTIONS = (
    "America/Anchorage",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/New_York",
    "America/Sao_Paulo",
    "America/Toronto",
    "America/Vancouver",
    "Asia/Dubai",
    "Asia/Singapore",
    "Asia/Tokyo",
    "Atlantic/Reykjavik",
    "Australia/Sydney",
    "Europe/Amsterdam",
    "Europe/Athens",
    "Europe/Berlin",
    "Europe/Dublin",
    "Europe/Lisbon",
    "Europe/London",
    "Europe/Madrid",
    "Europe/Oslo",
    "Europe/Paris",
    "Europe/Prague",
    "Europe/Rome",
    "Europe/Vienna",
    "Europe/Zurich",
    "Pacific/Auckland",
    "UTC",
)


class ZoneNameField(forms.CharField):
    """A compact IANA zone input: free text, validated, with suggestions.

    The alternative is a ``<select>`` of all 486 zones. That is fine for one
    admin inline row and unusable on a page with a row per leg: the Taos trip
    alone rendered nine such selects and 4360 of the page's 4948 ``<option>``
    elements were zone names, for a 358kb form.

    This is not a weaker check. ``validate_timezone_name`` is the same validator
    the model field uses, so a typo is still rejected rather than silently
    falling back to UTC at render time.
    """

    def __init__(self, *args, label_example="America/New_York", **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("max_length", 64)
        kwargs.setdefault("help_text", f"IANA zone name, e.g. {label_example}. Leave blank for UTC.")
        super().__init__(*args, **kwargs)
        self.validators.append(validate_timezone_name)

    def to_python(self, value):
        # ZoneInfo lookups are case-sensitive, and people type "america/denver".
        return super().to_python(value.strip() if isinstance(value, str) else value)


class LocalLegTimeMixin:
    """Local-time entry for a transport leg, shared by the admin and app forms.

    A leg's ``departure_at`` / ``arrival_at`` are stored in UTC, but nobody plans
    a trip in UTC, so both forms take a *local* wall-clock time plus an IANA
    zone and derive the UTC value on save. The raw UTC fields are excluded from
    the form entirely, so what is stored and what is displayed cannot disagree.

    This is a mixin rather than a shared base ModelForm because the two forms
    legitimately differ — the admin has a ``trip`` field because the inline
    needs it, the app formset does not because the parent is set for it, and the
    app page shows many rows at once so it needs a lighter zone control. The
    *conversion* is the part that must not be written twice: if the two ever
    disagreed, a leg entered in the app and one entered in the admin would store
    different values for the same displayed time.

    Subclasses pick their own zone control by overriding :meth:`zone_field`;
    ``declared_fields`` is rebuilt per subclass in ``__init_subclass__`` so
    that override is actually used. Building it once in the class body would
    bind the base class's version to both.
    """

    #: Set on forms whose zone inputs should be fed suggestions in the template.
    suggest_zones = False

    @staticmethod
    def zone_field(label_example):
        """The zone control. Overridden where a full dropdown is too heavy."""
        return forms.ChoiceField(
            choices=_timezone_choices(),
            required=False,
            help_text=f"IANA zone for this end, e.g. {label_example}",
        )

    @classmethod
    def local_time_fields(cls):
        return {
            "origin_timezone": cls.zone_field("America/New_York"),
            "destination_timezone": cls.zone_field("America/Denver"),
            "departure_local": LocalTimeField(
                required=False,
                label="Departs (local)",
                help_text="The clock time where it leaves. Give a duration to work out the arrival.",
            ),
            "duration_minutes": forms.IntegerField(
                required=False,
                min_value=1,
                max_value=60 * 24 * 30,
                label="Duration (minutes)",
                help_text="Fills in the arrival from the departure. Leave it blank to type the arrival instead.",
            ),
            "arrival_local": LocalTimeField(
                required=False,
                label="Arrives (local)",
                help_text="The clock time where it arrives. Leave it blank when you give a duration.",
            ),
        }

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # DeclaredFieldsMetaclass only collects `declared_fields` from bases, so
        # a plain mixin holding Field attributes is invisible to it and the
        # ModelForm fails with "Unknown field(s) (arrival_local, ...)".
        # Assigning here, per subclass, is both what the metaclass looks for and
        # what lets `zone_field` be overridden.
        cls.declared_fields = cls.local_time_fields()

    @staticmethod
    def _day_for(raw, form_date):
        """The calendar day a time belongs to: the form's Date, else a full old-style input's date."""
        if form_date is not None:
            return form_date
        return raw.date() if isinstance(raw, datetime) else None

    def seed_local_time_initial(self):
        """Show an existing leg's times as local clock times, and its duration in minutes."""
        if not self.instance.pk:
            return
        departure = localize(self.instance.departure_at, self.instance.origin_timezone)
        arrival = localize(self.instance.arrival_at, self.instance.destination_timezone)
        self.fields["departure_local"].initial = departure.time() if departure else None
        self.fields["arrival_local"].initial = arrival.time() if arrival else None
        duration = self.instance.duration
        if duration and duration.total_seconds() > 0:
            self.fields["duration_minutes"].initial = int(duration.total_seconds() // 60)

    def _resolve(self, raw, zone_name, zone_field_name, field_name, label, day):
        """Turn one local time into an aware UTC datetime (None when left blank)."""
        if raw is None:
            return None

        if isinstance(raw, datetime):
            if django_timezone.is_aware(raw):
                # Typed with its own offset — trust it, ignore the zone dropdown.
                return raw.astimezone(django_timezone.UTC)
            naive = datetime.combine(day, raw.time())
        else:
            naive = datetime.combine(day, raw)

        if django_timezone.is_aware(naive):
            return naive.astimezone(django_timezone.UTC)

        if not zone_name:
            self.add_error(
                zone_field_name,
                f"{label} needs a timezone to convert from, since no offset was included in the time.",
            )
            return None

        try:
            converted = local_to_utc(naive, zone_name)
        except (ZoneInfoNotFoundError, ValueError, KeyError):
            self.add_error(zone_field_name, f"{zone_name!r} is not a valid timezone.")
            return None

        if converted is None:
            self.add_error(zone_field_name, "Choose a timezone to convert from.")
        return converted

    @staticmethod
    def _first_time_after(raw, day, zone_name, not_before):
        """The first local day from ``day`` on whose clock time the arrival is not before departure.

        A time-only arrival can be on the next local day (an overnight flight), so try the
        following days in the destination's own zone rather than adding 24 hours in UTC.
        """
        arrival = None
        for extra in range(1, 8):
            candidate = datetime.combine(day + timedelta(days=extra), raw)
            if django_timezone.is_aware(candidate):
                arrival = candidate.astimezone(django_timezone.UTC)
            elif zone_name:
                arrival = local_to_utc(candidate, zone_name)
            if arrival is not None and arrival >= not_before:
                return arrival
        return None

    def clean_local_leg_times(self):  # noqa: C901
        """Derive the UTC fields and check the leg does not run backwards."""
        form_date = self.cleaned_data.get("date")
        dep_raw = self.cleaned_data.get("departure_local")
        arr_raw = self.cleaned_data.get("arrival_local")
        duration = self.cleaned_data.get("duration_minutes")

        if dep_raw is None:
            # Planned: no times, so it needs its day.
            self.instance.departure_at = self.instance.arrival_at = None
            if arr_raw is not None:
                self.add_error("arrival_local", "Give the departure time too.")
            if duration is not None:
                self.add_error("duration_minutes", "Give the departure time too.")
            if "date" in self.fields and not form_date:
                self.add_error("date", "Give the day, or the departure time.")
            return self.cleaned_data

        dep_day = self._day_for(dep_raw, form_date)
        if dep_day is None:
            self.add_error("date", "Give the day the leg starts.")
            return self.cleaned_data

        departure = self._resolve(
            dep_raw,
            self.cleaned_data.get("origin_timezone"),
            "origin_timezone",
            "departure_at",
            "Departure",
            dep_day,
        )
        if departure is not None:
            self.instance.departure_at = departure

        if duration is not None:
            arrival = departure + timedelta(minutes=duration) if departure is not None else None
        elif arr_raw is not None:
            arr_day = self._day_for(arr_raw, form_date) or dep_day
            arrival = self._resolve(
                arr_raw,
                self.cleaned_data.get("destination_timezone"),
                "destination_timezone",
                "arrival_at",
                "Arrival",
                arr_day,
            )
            if (
                arrival is not None
                and isinstance(arr_raw, time)
                and arr_raw.tzinfo is None
                and departure is not None
                and arrival < departure
            ):
                arrival = self._first_time_after(
                    arr_raw, arr_day, self.cleaned_data.get("destination_timezone"), departure
                )
        else:
            self.add_error("arrival_local", "Give a duration or an arrival time.")
            arrival = None

        if arrival is not None:
            self.instance.arrival_at = arrival
            if departure is not None and arrival < departure:
                self.add_error(
                    "arrival_local",
                    "Arrival is before departure. Check the local times and zones "
                    "— a leg arriving “the same day” locally can still be next "
                    "day in UTC.",
                )
        return self.cleaned_data


class RoughDurationField(forms.CharField):
    """A rough travel time typed the way itineraries write it: "~45 min", "2.5 hrs",
    "1 hr 15 min", "1:15". Stored as a timedelta (``TransportLeg.est_duration``)."""

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("max_length", 40)
        kwargs.setdefault("label", "Rough duration")
        kwargs.setdefault("help_text", "For a planned leg, e.g. “~45 min” or “2.5 hrs”.")
        super().__init__(**kwargs)

    def prepare_value(self, value):

        if isinstance(value, timedelta):
            minutes = int(value.total_seconds() // 60)
            hours, minutes = divmod(minutes, 60)
            return f"{hours} h {minutes} min" if hours and minutes else f"{hours} h" if hours else f"{minutes} min"
        return value

    def clean(self, value):
        from .logistics import rough_duration

        text = super().clean(value)
        if not text:
            return None
        duration = rough_duration(text)
        if duration is None:
            raise forms.ValidationError("Write it like “45 min”, “2.5 hrs” or “1 h 15 min”.")
        return duration


class TransportLegAdminForm(LocalLegTimeMixin, forms.ModelForm):
    """Admin inline form for a transport leg. See ``LocalLegTimeMixin``."""

    class Meta:
        model = TransportLeg
        fields = [
            "trip",
            "mode",
            "date",
            "operator",
            "service_number",
            "origin",
            "origin_city",
            "destination",
            "destination_city",
            "departure_local",
            "duration_minutes",
            "origin_timezone",
            "arrival_local",
            "destination_timezone",
            "cost",
            "currency",
            "notes",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The model default is "USD", so don't force the admin to retype it.
        self.fields["currency"].required = False
        self.seed_local_time_initial()

    def clean(self):
        cleaned_data = super().clean()
        self.clean_local_leg_times()
        return cleaned_data


class DayAdminForm(forms.ModelForm):
    """Edit a day, rejecting a roster that names someone not on the trip.

    ``Day.travelers`` is a free-form multi-select, so nothing stops a day from
    claiming a traveler who is not actually on the trip. That is almost always
    a slip — picking a name off the wrong trip, or a traveler who was removed
    from the trip afterwards — and it produces a day whose roster contradicts
    the trip it belongs to. Blank is always fine; that means the whole group.
    """

    class Meta:
        model = Day
        fields = [
            "trip",
            "day_number",
            "date",
            "theme",
            "meals_included",
            "travelers",
        ]

    def clean(self):
        cleaned_data = super().clean()
        validate_day_roster(cleaned_data.get("trip"), cleaned_data.get("travelers"))
        return cleaned_data


# ---------------------------------------------------------------------------
# Forms for the app's own editing views
#
# Above this line are the two forms the admin uses, which predate the editing
# views and are named for that. The forms below are the ones the CRUD views
# render. They deliberately do not reuse the admin forms by inheritance: an
# admin form is shaped by what the inline needs to show, and these are shaped
# by what one person editing one trip needs. The shared pieces that *are*
# genuinely shared — LocalTimeField and the roster rule — are shared by
# composition instead.
# ---------------------------------------------------------------------------


def _city_choices(trip=None):
    """Catalogue cities for the trip's and a day's city fields: approved ones, the trip's own (a city
    a member added is pending until staff review it) and the signed-in member's pending submissions,
    so a city just added from the city box is usable at once (day-first plan, P1)."""
    from apps.approval_system.models import ApprovalStatus
    from apps.core.current import get_user

    q = models.Q(approval_status=ApprovalStatus.APPROVED)
    user = get_user()
    if user is not None:
        q |= models.Q(submitted_by=user, approval_status=ApprovalStatus.PENDING)
    if trip is not None and trip.pk:
        q |= models.Q(pk__in=trip.cities.values("pk"))
    return City.objects.filter(q).select_related("region", "country").order_by("country__name", "name")


def _trip_city_choices(trip):
    """(grouped choices, {pk: zone}) for a trip's city boxes: **This trip** (its cities) first, then
    **Everywhere else** — the same list on every row and page (E5). The box shows This trip as chips;
    the list is its no-JavaScript fallback. Two queries, cached on the trip object."""
    cached = getattr(trip, "_city_select", None) if trip is not None else None
    if cached is not None:
        return cached
    cities = list(_city_choices(trip))
    zones = {str(city.pk): city.timezone for city in cities if city.timezone}
    own = set(trip.cities.values_list("pk", flat=True)) if trip is not None and trip.pk else set()
    if own:
        choices = [
            ("", "---------"),
            ("This trip", [(city.pk, str(city)) for city in cities if city.pk in own]),
            ("Everywhere else", [(city.pk, str(city)) for city in cities if city.pk not in own]),
        ]
    else:
        choices = [("", "---------"), *((city.pk, str(city)) for city in cities)]
    if trip is not None:
        trip._city_select = (choices, zones)
    return choices, zones


def _leg_city_fields(form, trip, names=("origin_city", "destination_city")):
    """A leg's from / to, a stay's city or a day's city: a type-to-search city box
    (``locations.widgets.CitySearchInput``) over any catalogue city, the trip's own offered first.
    Whatever is picked joins the trip's cities when the form saves (``SyncsTripCitiesMixin``)."""
    if names[0] not in form.fields:
        return
    choices, zones = _trip_city_choices(trip)
    for name in names:
        field = form.fields[name]
        field.queryset = _city_choices(trip)
        field.widget = CitySearchInput(zones=zones, attrs=field.widget.attrs)
        field.choices = choices


def option_choices(trip, day):
    """The options an item on ``day`` may belong to (its "In option" field): those of the day's groups."""
    if trip is None or day is None:
        return Option.objects.none()
    return (
        Option.objects.filter(group__trip=trip, group__day=day)
        .select_related("group")
        .order_by("group__order", "group_id", "order", "id")
    )


class InOptionMixin:
    """Gives an item's form an "In option" select (P4): one of the options on its day, or none (it's
    simply on the day). Set ``option_day`` before ``setup_option``; the field is dropped when the day has
    no options, so forms and their query counts are unchanged until a day has a group."""

    def setup_option(self, trip, day):
        if "option" not in self.fields:
            return
        choices = option_choices(trip, day)
        if not choices.exists() and not self.instance.option_id:
            del self.fields["option"]
            return
        field = self.fields["option"]
        field.queryset = choices
        field.label = "In option"
        field.label_from_instance = lambda o: f"{o.group.prompt}: {o.title}"
        field.help_text = "Part of a “choose one” on this day: it counts once that option is picked."


class SyncsTripCitiesMixin:
    """After saving, bring the trip's cities up to date (``trip_cities.sync``): a city picked from
    "Everywhere else", or the city of a catalogue place, becomes one of the trip's."""

    def save(self, commit=True):
        obj = super().save(commit)
        trip = (
            getattr(self, "trip", None)
            or getattr(obj, "trip", None)
            or getattr(getattr(obj, "day", None), "trip", None)
        )
        if commit and trip is not None:
            from . import trip_cities

            trip_cities.sync(trip)
        return obj


#: Offered for a trip's home currency besides its own and its creator's (Other… covers the rest).
HOME_CURRENCY_CHOICES = ("USD", "EUR", "GBP", "CAD", "AUD", "CHF", "JPY")


class CoverPhotoForm(PictureFormMixin, forms.Form):
    """Settings' Booklet cover (``Trip.cover_photo``), posted with the trip's own form: upload a picture with the
    site's usual picture field (``partials/_picture_field.html``; it joins the trip's photos), or choose one of
    the trip's photos, or take it off the cover. An upload wins over a choice."""

    def __init__(self, *args, trip=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.trip = trip
        self.setup_picture()
        self.fields["picture"].label = "Upload a cover photo"
        self.fields["picture"].help_text = (
            f"JPEG, PNG, WebP or iPhone HEIC, up to {MAX_PICTURE_MB} MB. A wide "
            "picture fills the cover best. It also joins the trip's photos."
        )
        self.fields["remove_picture"].label = "Take the photo off the cover (it stays in the trip's photos)"
        # The trip's photos to choose from: one query, only when the trip has an album.
        self.photos = [item.media for item in trip.photos()] if trip is not None and trip.album_id else []
        self.fields["choose"] = forms.TypedChoiceField(
            required=False,
            coerce=int,
            empty_value=None,
            label="Or choose one of the trip's photos",
            choices=[(media.pk, media.title or str(media.pk)) for media in self.photos],
            widget=forms.RadioSelect,
        )
        if trip is not None and trip.cover_photo_id:
            self.initial["choose"] = trip.cover_photo_id

    def save(self, user):
        """Apply the choice to ``self.trip``; returns True when the cover changed."""
        trip, data = self.trip, self.cleaned_data
        if data.get("picture"):
            (media,) = trip.add_photos([data["picture"]], user)
        elif data.get("remove_picture"):
            media = None
        elif data.get("choose"):
            media = next((m for m in self.photos if m.pk == data["choose"]), trip.cover_photo)
        else:
            return False
        if (media.pk if media else None) == trip.cover_photo_id:
            return False
        trip.cover_photo = media
        trip.save(update_fields=["cover_photo"])
        return True


class TripForm(forms.ModelForm):
    """Create or edit a trip.

    ``created_by`` and ``deleted_at`` are not fields. Ownership is set by the
    view from the session and is not something a form should be able to
    overwrite, and deletion is a separate action with its own confirmation.
    """

    def __init__(self, *args, **kwargs):
        # A ModelForm does not pick the model's field defaults up as initial:
        # BaseModelForm.__init__ builds its own object_data (empty when there is
        # no instance) and Form.__init__ assigns straight over self.initial, so
        # a class-level `initial = {...}` is silently discarded. It has to be
        # passed through the constructor instead, or the status select opens on
        # its first blank choice and the reader has to choose a planning stage
        # before a new trip can be saved.
        user = kwargs.pop("user", None)
        initial = {}
        settings_obj = getattr(user, "settings", None) if user is not None else None
        preferred = (getattr(settings_obj, "preferred_currency", "") or "USD").upper()
        if not (kwargs.get("instance") and kwargs["instance"].pk):
            # New trips only: `initial` beats the instance's value, so setting the status here for an
            # existing trip made Settings open on Starting and a save reset it.
            initial["status"] = Trip.Status.STARTING
            initial["home_currency"] = preferred  # a new trip starts in its creator's currency (E4)
        initial.update(kwargs.get("initial") or {})
        kwargs["initial"] = initial
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)
        travellers = self.fields["travelers"]
        travellers.queryset = traveller_circle(user, self.instance)
        travellers.label_from_instance = traveller_label
        # Home currency (E4): no lookups, so Edit trip's query count holds. The current one, the
        # creator's, the common ones, and Other… for the rest.
        self.fields["home_currency"] = currencies.CurrencyField(
            required=False,  # blank: Trip.save() takes the creator's preferred currency
            label="Home currency",
            help_text=Trip._meta.get_field("home_currency").help_text,
            widget=CurrencySelect([self.instance.home_currency, preferred, *HOME_CURRENCY_CHOICES], styled=False),
        )
        # The daily food allowance's currency (budget-estimates B2): blank = the home currency.
        self.fields["food_allowance_currency"] = currencies.CurrencyField(
            required=False,
            label="Daily food currency",
            help_text="Blank: the trip's home currency.",
            widget=CurrencySelect(
                [
                    self.instance.food_allowance_currency or self.instance.home_currency,
                    preferred,
                    *HOME_CURRENCY_CHOICES,
                ],
                allow_blank=True,
                styled=False,
            ),
        )
        if "cities" in self.fields:
            # Chips: type to add, × to remove (day-first plan, P1); a city something on the trip
            # uses can't be removed (clean_cities). The trip's cities also fill themselves in.
            trip = self.instance if self.instance.pk else None
            self.fields["cities"].queryset = _city_choices(trip)
            self.fields["cities"].label_from_instance = str  # "Kansas City, KS, US" tells same names apart
            cities = self.fields["cities"]
            cities.widget = CitySearchMultiple(attrs={"size": 6})
            cities.help_text = "Filled in from the days, stays and legs as you plan; add others you're thinking of."

    class Meta:
        model = Trip
        fields = (
            "name",
            "destination",
            "cities",
            "start_date",
            "end_date",
            "travelers",
            "budget",
            "structure",
            "status",
            "home_currency",
            "food_allowance",
            "food_allowance_currency",
            "notes",
        )
        help_texts = {
            "budget": "Shown on your trip list and the public view. It doesn't change the budget plan.",
            "structure": "How planned the trip is. Shown on your trip list and the public view.",
            "status": "A label for how far along planning is. It doesn't change who can see the trip; "
            "the trip page shows Completed on its own once the dates have passed.",
        }
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 5}),
            # Tick boxes: in a multi-select one plain click drops everyone else (F3).
            "travelers": forms.CheckboxSelectMultiple,
            "start_date": DateInput(styled=False),
            "end_date": DateInput(styled=False),
        }

    def clean_cities(self):
        cities = self.cleaned_data.get("cities")
        if not self.instance.pk or cities is None:
            return cities
        from . import trip_cities

        kept = {city.pk for city in cities}
        removed = [city for city in self.instance.cities.all() if city.pk not in kept]
        if removed:
            used = trip_cities.used_by(self.instance)
            refused = [
                f"{city.name} is used by {', '.join(used[city.pk][:3])}{' and more' if len(used[city.pk]) > 3 else ''}"
                for city in removed
                if city.pk in used
            ]
            if refused:
                raise forms.ValidationError("; ".join(refused) + ". Change those first.")
        return cities

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get("start_date")
        end = cleaned_data.get("end_date")
        # Not a model constraint: the admin has never enforced it either, and
        # an end before the start is nonsense that renders as a negative
        # number of nights once it reaches the page.
        if start and end and end < start:
            self.add_error(
                "end_date",
                "The end date cannot be before the start date.",
            )
        return cleaned_data


class AddTravelerForm(forms.Form):
    """Add a traveler by name, from the trip form.

    A plain ``Form``, not a ``ModelForm``, and deliberately *not* a field called
    ``name``: this form is bound to the same POST data as ``TripForm``, which
    has a ``name`` field of its own. A ModelForm here would read the trip's
    name out of the shared payload and create a traveler called after the trip.

    Traveler rows are a shared roster — one person can be on several trips — so
    this is the only place the app creates one, and it deliberately does not
    offer to edit an existing traveler. Renaming somebody from inside one trip's
    form would silently change every other trip they appear on.
    """

    new_traveler_name = forms.CharField(
        required=False,
        label="Add someone who isn't listed",
        max_length=120,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )

    def __init__(self, *args, trip=None, circle=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.trip = trip
        self.circle = circle if circle is not None else Traveler.objects.none()
        self.match = None  # the person in the circle the typed name means, if any

    def clean_new_traveler_name(self):
        # Normalise before it is used as a key. "Ada " and "Ada" are the same
        # person, and a trailing space is exactly how a duplicate roster row
        # gets created by accident.
        name = self.cleaned_data["new_traveler_name"].strip()
        if not name:
            return name
        matches = list(self.circle.filter(name__iexact=name))
        if len(matches) > 1:
            on_trip = set()
            if self.trip is not None and self.trip.pk:
                on_trip = set(self.trip.travelers.values_list("pk", flat=True))
            matches_on_trip = [person for person in matches if person.pk in on_trip]
            if len(matches_on_trip) != 1:
                raise forms.ValidationError(f"More than one person is called {name}. Tick the right one in Travelers.")
            matches = matches_on_trip
        self.match = matches[0] if matches else None
        return name


# ---------------------------------------------------------------------------
# Subsection formsets
#
# The trip-level lists on the edit page: lodging, transport, confirmations,
# contacts and booking tasks. They are formsets rather than separate pages so a
# person adding a hotel and its confirmation number does it in one submit, which
# is how the two are actually entered.
#
# Days are deliberately *not* here. A day owns meals and sections, so it is its
# own page with its own formsets; see DayFormSet usage in views.py.
# ---------------------------------------------------------------------------


class LocatingStayMixin:
    """On save, look a stay's address up (``Lodging.locate``: the trip map's pin) and give
    the days it covers its city where they have none (``Lodging.fill_day_cities``);
    ``days_filled`` says how many."""

    days_filled = 0

    def save(self, commit=True):
        self.instance.locate(
            address_changed="address" in self.changed_data,
            coordinates_edited=bool({"latitude", "longitude"} & set(self.changed_data)),
        )
        stay = super().save(commit)
        if commit:
            self.days_filled = stay.fill_day_cities()
        return stay


class CostFieldsMixin:
    """An item's cost and what it means (budget-estimates B1; ``apps/trips/costs.py``): the amount and currency
    it already had, plus **Cost is** (the bases its kind offers, blank = the kind's default), **People** (when
    it's not everyone) and **Rooms** (per room per night only; Alpine shows it then, and a no-JS form shows it
    always). All optional. ``_form_fields.html`` renders them together, as ``partials/_cost_fields.html``, where
    the amount would be, with a live preview line; the saved figure is always worked out in Python. Call
    ``setup_cost(kind, amount_field)`` at the end of ``__init__``."""

    cost_amount_field = None
    cost_kind = None
    #: Short item forms (short-forms F1): the amount, currency and preview stay up front, **Cost is** / **People**
    #: / **Rooms** go into the form's **More details** fold (``partials/_cost_more.html``).
    cost_split = False

    def setup_cost(self, kind, amount_field):
        from .costs import BASES_FOR, Basis

        self.cost_kind, self.cost_amount_field = kind, amount_field
        allowed = BASES_FOR[kind]
        if "cost_basis" in self.fields:
            field = self.fields["cost_basis"]
            field.choices = [("", f"{Basis(allowed[0]).label} (usual)")] + [(b.value, b.label) for b in allowed]
            field.required = False
            field.widget.attrs["data-cost"] = "basis"
        if "rooms" in self.fields and Basis.PER_ROOM_NIGHT not in allowed:
            del self.fields["rooms"]
        marks = {amount_field: "amount", "cost_people": "people", "rooms": "rooms", "currency": "currency"}
        for name, mark in marks.items():
            if name in self.fields:
                self.fields[name].widget.attrs["data-cost"] = mark
                if name != "currency":
                    self.fields[name].required = False
        if amount_field in self.fields:  # one name everywhere; "Cost is" says what it means
            self.fields[amount_field].label = "Cost"

    @property
    def cost_block_hidden(self):
        """The fields ``_cost_fields.html`` draws, so the general field loop skips them."""
        return [name for name in ("currency", "cost_basis", "cost_people", "rooms") if name in self.fields]

    @property
    def cost_block_at(self):
        return self.cost_amount_field

    @property
    def cost_amount_bound(self):
        return self[self.cost_amount_field]

    @property
    def cost_nights(self):
        """The item's nights for the preview (a stay's, a stay option's), else None."""
        from .costs import nights_for

        try:
            return nights_for(self.instance)
        except (AttributeError, KeyError, TypeError):
            return None

    @property
    def cost_people_default(self):
        """How many people the item's cost is for when People is blank (``costs.people_for``), for the preview.
        A choice's options share their group's answer, so the options formset costs one lookup, not one a row."""
        from .costs import people_for, roster_count

        item = self.instance
        try:
            if type(item).__name__ == "Option":
                group = item.group
                if not hasattr(group, "_cost_people_default"):
                    group._cost_people_default = roster_count(group.day, group.trip) or None
                return group._cost_people_default
            trip = (
                item.trip
                if hasattr(item, "trip_id") and item.trip_id
                else (item.day.trip if getattr(item, "day_id", None) else None)
            )
            if trip is None:
                return None
            if getattr(item, "day_id", None):
                day = item.day
            else:
                when = getattr(item, "date", None) or getattr(item, "check_in", None)
                day = trip.days.filter(date=when).first() if when else None
            return people_for(item, day, trip)[0] or None
        except (AttributeError, KeyError, TypeError, ValueError):
            return None

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("cost_basis") != "room_night" and "rooms" in cleaned:
            cleaned["rooms"] = None  # rooms only mean something per room per night
        return cleaned


class MoreDetailsMixin:
    """A short item form (short-forms F1, ``docs/plans/short-forms.md``): the fields named in ``MORE`` fold under
    **More details** (``_form_fields.html``, the leg page, the choice page's option rows); everything else is up
    front, so a field added later shows up front. Never folded: ``travelers`` (the item panel's people tab) and the
    cost amount. The fold stays closed and its summary lists what's filled; it opens by itself only on an error."""

    MORE = ()
    #: Never listed in the summary: they always hold something.
    MORE_UNLISTED = ("order",)

    @property
    def more_names(self):
        keep = {"travelers", getattr(self, "cost_amount_field", None)}
        return [name for name in self.MORE if name in self.fields and name not in keep]

    @property
    def more_fields(self):
        return [self[name] for name in self.more_names]

    @property
    def more_filled(self):
        labels = []
        for name in self.more_names:
            if name in self.MORE_UNLISTED:
                continue
            value = self[name].value()
            if value in (None, "", [], (), False, 0, "0") or (isinstance(value, str) and not value.strip()):
                continue
            label = str(self.fields[name].label or name.replace("_", " ")).strip()
            labels.append(label[:1].lower() + label[1:] if not label[:2].isupper() else label)
        return labels

    @property
    def more_summary(self):
        filled = self.more_filled
        if len(filled) <= 3:
            return ", ".join(filled)
        return f"{', '.join(filled[:2])}, {len(filled) - 2} more"

    @property
    def more_open(self):
        return self.is_bound and any(self[name].errors for name in self.more_names)


class LodgingForm(
    MoreDetailsMixin, CostFieldsMixin, InOptionMixin, SyncsTripCitiesMixin, LocatingStayMixin, forms.ModelForm
):
    """One place to stay. Check-out has to follow check-in."""

    cost_split = True
    MORE = ("cost_basis", "cost_people", "rooms", "notes", "no_booking", "option", "latitude", "longitude")

    class Meta:
        model = Lodging
        fields = [
            "name",
            "address",
            "city",
            "latitude",
            "longitude",
            "check_in",
            "check_out",
            "nightly_rate",
            "currency",
            "cost_basis",
            "cost_people",
            "rooms",
            "notes",
            "no_booking",
            "option",
        ]
        widgets = {
            "address": forms.Textarea(attrs={"rows": 2}),
            "notes": forms.Textarea(attrs={"rows": 2}),
            "check_in": DateInput(styled=False),
            "check_out": DateInput(styled=False),
        }

    def __init__(self, *args, **kwargs):
        given = "currency" in (kwargs.get("initial") or {})
        super().__init__(*args, **kwargs)
        trip = self.instance.trip if self.instance.trip_id else None
        _leg_city_fields(self, trip, names=("city",))
        check_in = self.instance.check_in or self.initial.get("check_in")
        self.setup_option(trip, trip.days.filter(date=check_in).first() if trip and check_in else None)
        if trip is not None:  # home + the city's local currency (E4)
            currencies.setup(
                self, "currency", trip, [self.initial.get("city") or self.instance.city_id], given_initial=given
            )
        self.setup_cost("stay", "nightly_rate")
        if "latitude" in self.fields:  # the pin, in More details (short-forms F1; was the "Adjust the pin" fold)
            self.fields[
                "latitude"
            ].help_text = "Found from the address. Without an address the map uses the city's centre."

    def clean(self):
        cleaned_data = super().clean()
        check_in = cleaned_data.get("check_in")
        check_out = cleaned_data.get("check_out")
        if check_in and check_out and check_out < check_in:
            self.add_error("check_out", "Check-out cannot be before check-in.")
        return cleaned_data


class TransportLegForm(CostFieldsMixin, SyncsTripCitiesMixin, LocalLegTimeMixin, forms.ModelForm):
    """One transport leg, entered by local times like the admin inline.

    Same conversion as the admin — see ``LocalLegTimeMixin``. Two deliberate
    differences:

    * ``trip`` is absent, because a formset sets the parent itself and exposing
      it would let a post point a leg at a different trip.
    * Zones are free text with suggestions rather than a dropdown of all 486.
      This form is rendered once per leg on one page, and nine full zone selects
      made the Taos edit form 358kb — see ``ZoneNameField``.
    """

    suggest_zones = True

    @staticmethod
    def zone_field(label_example):
        return ZoneNameField(
            label_example=label_example,
            help_text=f"Filled in from the city; change it for an airport in another zone. "
            f"An IANA zone name, e.g. {label_example}.",
        )

    class Meta:
        model = TransportLeg
        fields = [
            "mode",
            "date",
            "est_duration",
            "origin",
            "origin_city",
            "origin_timezone",
            "departure_local",
            "duration_minutes",
            "destination",
            "destination_city",
            "destination_timezone",
            "arrival_local",
            "operator",
            "service_number",
            "cost",
            "currency",
            "cost_basis",
            "cost_people",
            "notes",
        ]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2}), "date": DateInput(styled=False)}
        help_texts = {"date": "The day it happens. Filled in from the departure once there is one."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.trip_id:  # home + both ends' local currencies (E4)
            currencies.setup(
                self, "currency", self.instance.trip, [self.instance.origin_city_id, self.instance.destination_city_id]
            )
        self.setup_cost("leg", "cost")
        # Point the zone inputs at the datalist the formset renders once. The
        # id is the datalist leg_form.html renders once (COMMON_ZONE_SUGGESTIONS).
        for name in ("origin_timezone", "destination_timezone"):
            self.fields[name].widget.attrs["list"] = "transport-zone-suggestions"
            self.fields[name].widget.attrs["placeholder"] = "America/Denver"
        _leg_city_fields(self, getattr(self.instance, "trip", None) if self.instance.trip_id else None)
        self.seed_local_time_initial()
        if "est_duration" in self.fields:
            self.fields["est_duration"] = RoughDurationField()
        # "Also add the return trip": a second leg with the ends swapped, made on save.
        # Added here, not declared, because LocalLegTimeMixin rebuilds declared_fields.
        self.fields["add_return"] = forms.BooleanField(
            required=False,
            label="Also add the return trip",
            help_text="Makes a second leg back the other way when you save; only its times are needed.",
        )
        self.fields["return_departure_local"] = LocalTimeField(
            required=False,
            label="Return departs (local)",
            help_text="The clock time where this leg arrives (the destination's zone).",
        )
        self.fields["return_duration_minutes"] = forms.IntegerField(
            required=False,
            min_value=1,
            max_value=60 * 24 * 30,
            label="Return duration (minutes)",
            help_text="Fills in the return's arrival. Leave it blank to type the arrival instead.",
        )
        self.fields["return_arrival_local"] = LocalTimeField(
            required=False,
            label="Return arrives (local)",
            help_text="The clock time back where this leg left from (the origin's zone).",
        )
        self.fields["return_date"] = forms.DateField(
            required=False,
            label="Return day",
            widget=DateInput(styled=False),
            help_text="The day the return starts. Use it on its own for a planned return.",
        )
        # Booking-todos K1: the return joins the way out's open to-dos and confirmations. Ticked when the
        # way out has either, so a round trip bought as one ticket stays one booking.
        self.fields["same_booking"] = forms.BooleanField(
            required=False,
            label="Same booking as the way out",
            help_text="The return joins this leg's open to-dos and confirmations (one ticket for both ways).",
        )
        if self.instance.pk and not self.is_bound:
            self.initial["same_booking"] = (
                BookingTask.for_item(self.instance).filter(done=False).exists()
                or Confirmation.for_item(self.instance).exists()
            )
        self._return_times = None
        self.return_leg = None

    def clean(self):
        cleaned_data = super().clean()
        self.fill_from_cities(cleaned_data)
        self.clean_local_leg_times()
        if cleaned_data.get("add_return"):
            self._clean_return(cleaned_data)
        return cleaned_data

    @staticmethod
    def fill_from_cities(cleaned_data):
        """A blank zone takes its city's zone, and a blank From / To its city's name (E5), before the
        local times are converted, so it works without JavaScript; a zone typed in is kept."""
        for end in ("origin", "destination"):
            city = cleaned_data.get(f"{end}_city")
            if city is None:
                continue
            if not cleaned_data.get(f"{end}_timezone") and city.timezone:
                cleaned_data[f"{end}_timezone"] = city.timezone
            if not (cleaned_data.get(end) or "").strip():
                cleaned_data[end] = city.name

    def _return_utc(self, raw, zone_name, field, day):
        """A return time as aware UTC: typed with an offset is trusted, else converted
        in ``zone_name`` (the swapped end's zone) on ``day``."""
        if raw is None:
            self.add_error(field, "Needed for the return trip.")
            return None
        if isinstance(raw, datetime):
            if django_timezone.is_aware(raw):
                return raw.astimezone(django_timezone.UTC)
            naive = datetime.combine(day, raw.time())
        else:
            naive = datetime.combine(day, raw)
        if django_timezone.is_aware(naive):
            return naive.astimezone(django_timezone.UTC)
        if not zone_name:
            self.add_error(field, "Give this leg's time zones so the return time can be converted.")
            return None
        try:
            converted = local_to_utc(naive, zone_name)
        except (ZoneInfoNotFoundError, ValueError, KeyError):
            self.add_error(field, f"{zone_name!r} is not a valid timezone.")
            return None
        if converted is None:
            self.add_error(field, "Give this leg's time zones so the return time can be converted.")
        return converted

    def _clean_return(self, cleaned_data):  # noqa: C901
        """The return leaves from this leg's destination zone and arrives in its origin zone.
        With no return times it is a planned return on ``return_date``."""
        dep_raw = cleaned_data.get("return_departure_local")
        arr_raw = cleaned_data.get("return_arrival_local")
        duration = cleaned_data.get("return_duration_minutes")
        return_date = cleaned_data.get("return_date")

        if dep_raw is None:
            if arr_raw is not None:
                self.add_error("return_arrival_local", "Give the return departure time too.")
            if duration is not None:
                self.add_error("return_duration_minutes", "Give the return departure time too.")
            if not return_date:
                self.add_error("return_date", "Give the return's day, or its departure and arrival times.")
                return
            outbound_day = self.instance.date or cleaned_data.get("date")
            if self.instance.departure_local is not None:
                outbound_day = self.instance.departure_local.date()
            if outbound_day and return_date < outbound_day:
                self.add_error("return_date", "The return can't be before this leg.")
                return
            self._return_times = ("planned", return_date)
            return

        return_day = self._day_for(dep_raw, return_date)
        if return_day is None:
            self.add_error("return_date", "Give the day the return starts.")
            return
        departure = self._return_utc(
            dep_raw, cleaned_data.get("destination_timezone"), "return_departure_local", return_day
        )
        if duration is not None:
            arrival = departure + timedelta(minutes=duration) if departure is not None else None
        elif arr_raw is not None:
            arr_day = self._day_for(arr_raw, return_date) or return_day
            arrival = self._return_utc(arr_raw, cleaned_data.get("origin_timezone"), "return_arrival_local", arr_day)
            if (
                arrival is not None
                and isinstance(arr_raw, time)
                and arr_raw.tzinfo is None
                and departure is not None
                and arrival < departure
            ):
                arrival = self._first_time_after(arr_raw, arr_day, cleaned_data.get("origin_timezone"), departure)
        else:
            self.add_error("return_arrival_local", "Give a duration or an arrival time.")
            arrival = None
        if departure is None or arrival is None:
            return
        if arrival < departure:
            self.add_error("return_arrival_local", "The return arrives before it departs. Check the times.")
            return
        outbound_arrival = self.instance.arrival_at
        if outbound_arrival and departure < outbound_arrival:
            self.add_error("return_departure_local", "The return leaves before this leg arrives.")
            return
        self._return_times = (departure, arrival)

    def save(self, commit=True):
        leg = super().save(commit)
        if commit and self._return_times:
            first, second = self._return_times
            if first == "planned":  # a planned return: its day only
                times = {"date": second}
            else:
                times = {"departure_at": first, "arrival_at": second}
            self.return_leg = TransportLeg.objects.create(
                trip=leg.trip,
                mode=leg.mode,
                operator=leg.operator,
                origin=leg.destination,
                destination=leg.origin,
                origin_city=leg.destination_city,
                destination_city=leg.origin_city,
                origin_timezone=leg.destination_timezone,
                destination_timezone=leg.origin_timezone,
                currency=leg.currency,
                cost_basis=leg.cost_basis,
                cost_people=leg.cost_people,
                **times,
            )  # Not copied: service number, cost (its basis and people are), notes (they differ on the way back).
            if self.cleaned_data.get("same_booking"):  # one booking for both ways (K1)
                for task in BookingTask.for_item(leg).filter(done=False):
                    task.link(self.return_leg)
                for confirmation in Confirmation.for_item(leg):
                    confirmation.link(self.return_leg)
            self._return_times = None
        return leg


def linkable_choices(trip):
    """Every item of ``trip`` a contact or info note can be linked to, as ("kind:pk", label)
    choices in day order (U4): each day, then its legs, the stays checking in, activities, meals
    and sections."""
    from .models import LINKABLE, item_label  # noqa: F401  (LINKABLE documents the kinds)

    days = list(trip.days.order_by("date", "day_number"))
    legs = list(trip.transport.all())
    stays = list(trip.lodging.all())
    activities = list(trip.activities.all())
    meals = list(Meal.objects.filter(day__trip=trip).order_by("order", "id"))
    sections = list(Section.objects.filter(day__trip=trip).order_by("order", "id"))
    choices = []
    for day in days:
        prefix = f"Day {day.day_number}"
        choices.append((f"day:{day.pk}", f"{prefix} (the whole day)"))
        choices += [(f"leg:{leg.pk}", f"{prefix} · {item_label(leg)}") for leg in legs if leg.date == day.date]
        choices += [(f"stay:{stay.pk}", f"{prefix} · {stay.name}") for stay in stays if stay.check_in == day.date]
        choices += [(f"activity:{a.pk}", f"{prefix} · {a.title}") for a in activities if a.day_id == day.pk]
        choices += [(f"meal:{m.pk}", f"{prefix} · {m.name}") for m in meals if m.day_id == day.pk]
        choices += [(f"section:{sec.pk}", f"{prefix} · {item_label(sec)}") for sec in sections if sec.day_id == day.pk]
    dated = {day.date for day in days}
    choices += [(f"leg:{leg.pk}", item_label(leg)) for leg in legs if leg.date not in dated]
    choices += [(f"stay:{stay.pk}", stay.name) for stay in stays if stay.check_in not in dated]
    return choices


class _LinksMixin:
    """A ``links`` field ticking which of the trip's items this contact or note is linked to;
    ``save_links()`` adds and removes ItemLink rows to match (never touching other trips)."""

    def setup_links(self, trip):
        from django.contrib.contenttypes.models import ContentType

        from .models import LINKABLE

        self.trip = trip
        self.fields["links"] = forms.MultipleChoiceField(
            choices=linkable_choices(trip),
            required=False,
            widget=forms.CheckboxSelectMultiple,
            label="Show it on",
            help_text="It appears on these items and their days, and always in Reference.",
        )
        if self.instance.pk:
            kinds = {ContentType.objects.get_for_model(model).pk: kind for kind, model in LINKABLE.items()}
            self.initial["links"] = [
                f"{kinds[link.target_type_id]}:{link.target_id}"
                for link in self.instance.item_links.all()
                if link.target_type_id in kinds
            ]

    def save_links(self):
        from .models import LINKABLE

        wanted = set(self.cleaned_data.get("links") or [])
        current = set(self.initial.get("links") or [])
        for value in wanted - current:
            kind, pk = value.split(":")
            target = LINKABLE[kind].objects.filter(pk=pk).first()  # deleted since the page loaded: skip it (S5)
            if target is not None:
                ItemLink.link(self.instance, target)
        for value in current - wanted:
            kind, pk = value.split(":")
            target = LINKABLE[kind].objects.filter(pk=pk).first()
            if target is not None:
                ItemLink.unlink(self.instance, target)


class ContactEditForm(_LinksMixin, forms.ModelForm):
    """A contact on its own page (``trips:contact_edit``), with the items it's linked to."""

    class Meta:
        model = Contact
        fields = ["name", "role", "phone", "email", "address", "url", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2}), "address": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, trip, **kwargs):
        super().__init__(*args, **kwargs)
        self.setup_links(trip)


class TripInfoForm(_LinksMixin, forms.ModelForm):
    """An info note on its own page (``trips:info_edit``), with the items it's linked to."""

    class Meta:
        model = TripInfo
        fields = ["title", "body", "url", "order"]
        widgets = {"body": forms.Textarea(attrs={"rows": 8})}

    def __init__(self, *args, trip, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["order"].required = False
        self.setup_links(trip)

    def clean_order(self):
        return self.cleaned_data.get("order") or 0


class QuickContactForm(forms.Form):
    """Create a contact from an item's Contacts & info block."""

    name = forms.CharField(max_length=200)
    role = forms.CharField(max_length=120, required=False)
    phone = forms.CharField(max_length=40, required=False)
    email = forms.EmailField(required=False)


class QuickInfoForm(forms.Form):
    """Create an info note from an item's Contacts & info block."""

    title = forms.CharField(max_length=200)
    body = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))


def cover_choices(trip):
    """What a to-do can cover (booking-todos K1), grouped by day: ``(choices, items)`` where choices are
    ``[(group label, [(key, label), …]), …]`` — each day's legs, stays checking in and activities, then
    "Not on a day" — and items maps a key (``leg-<pk>``, ``stay-<pk>``, ``activity-<pk>``) to its item.
    Built once per trip object (four queries), so a page with several to-do forms pays for it once."""
    cached = getattr(trip, "_cover_choices", None)
    if cached is not None:
        return cached
    days = list(trip.days.order_by("date", "day_number"))
    by_date = {day.date: day for day in days if day.date}
    groups = {day.pk: [] for day in days}
    loose, items = [], {}

    def put(key, item, text, day):
        items[key] = item
        (groups[day.pk] if day is not None else loose).append((key, text))

    for leg in trip.transport.all():
        put(f"leg-{leg.pk}", leg, f"{leg.get_mode_display()}: {leg.origin} → {leg.destination}", by_date.get(leg.date))
    for stay in trip.lodging.order_by("check_in", "pk"):
        put(f"stay-{stay.pk}", stay, f"Stay: {stay.name}", by_date.get(stay.check_in))
    for activity in trip.activities.select_related("day").order_by("day__date", "start_time", "order", "pk"):
        put(
            f"activity-{activity.pk}",
            activity,
            f"{activity.get_kind_display()}: {activity.title}",
            activity.day if activity.day_id in groups else None,
        )
    choices = [
        (f"Day {day.day_number}" + (f" · {day.date:%a %b} {day.date.day}" if day.date else ""), groups[day.pk])
        for day in days
        if groups[day.pk]
    ]
    if loose:
        choices.append(("Not on a day", loose))
    trip._cover_choices = (choices, items)
    return trip._cover_choices


def cover_key(item):
    """``leg-<pk>`` / ``stay-<pk>`` / ``activity-<pk>``: an item's value in ``covers``."""
    from .booking_tasks import kind_of

    return f"{kind_of(item)}-{item.pk}"


class BookingTaskForm(BlankOrderFallbackMixin, forms.ModelForm):
    """One outstanding booking or confirmation.

    ``day`` and ``confirmation`` are both optional and both SET_NULL on the
    model, so deleting the thing a task pointed at drops the link rather than the
    task. That is why neither is required here. **Covers** (booking-todos K1) is every leg, stay and
    activity it's about — a round trip, a connection, a hotel and its transfer — saved as ``TaskLink``s.
    """

    covers = forms.MultipleChoiceField(
        required=False,
        label="Covers",
        widget=forms.CheckboxSelectMultiple,
        help_text="Every journey, stay or activity this booking is for; each then shows it as “Still to book”.",
    )

    class Meta:
        model = BookingTask
        fields = [
            "title",
            "priority",
            "due",
            "due_note",
            "day",
            "confirmation",
            "done",
            "order",
            "notes",
        ]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2}), "due": DateInput(styled=False)}

    #: Pickers narrowed to the task's own trip.
    trip_scoped_fields = ("day", "confirmation")

    def __init__(self, *args, trip=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.cover_items = {}
        if trip is not None:
            # On its own page (trips:task_new / task_edit, edit-by-day plan E2) the pickers offer only
            # this trip's own things: a hand-written POST naming another trip's day or leg is refused.
            for name in self.trip_scoped_fields:
                self.fields[name].queryset = self.fields[name].queryset.filter(trip=trip)
            choices, self.cover_items = cover_choices(trip)
            self.fields["covers"].choices = choices
        if self.instance.pk and "covers" not in self.initial:
            self.initial["covers"] = [cover_key(item) for item in self.instance.covered()]
        # `order` has a model default of 0 but is not blank, so a ModelForm
        # would make it a *required* field — asking somebody to type 0 into a
        # sort column to save a booking task. Left blank it falls back to the
        # model default, because an omitted value skips the field entirely
        # rather than storing an empty string.
        self.fields["order"].required = False

    def cover_groups(self):
        """The Covers checkboxes for the template: [(group label, [(key, label, ticked), …]), …]."""
        value = self["covers"].value() or []
        ticked = {str(v) for v in (value if isinstance(value, (list, tuple)) else [value])}
        return [
            (group, [(key, text, key in ticked) for key, text in options])
            for group, options in self.fields["covers"].choices
        ]

    def save(self, commit=True):
        task = super().save(commit=commit)
        if commit:
            self.save_covers(task)
        return task

    def save_covers(self, task):
        """Make the to-do's links match the ticked boxes (adds and removes links, never items)."""
        wanted = {key: self.cover_items[key] for key in self.cleaned_data.get("covers", []) if key in self.cover_items}
        for link in task.links.select_related("content_type"):
            if link.item is None or cover_key(link.item) not in wanted:
                link.delete()
            else:
                wanted.pop(cover_key(link.item))
        for item in wanted.values():
            task.link(item)


class LodgingAdminForm(LocatingStayMixin, forms.ModelForm):
    """Admin form for a stay: looks the address up on save, like the stay page."""

    class Meta:
        model = Lodging
        fields = "__all__"


class TripRateForm(forms.ModelForm):
    """An editor's own exchange rate for this trip (site roadmap R10): 1 <from> = <rate> <to>.
    It wins over the ECB rate on the budget page and the estimate, in both directions."""

    class Meta:
        model = TripRate
        fields = ["from_currency", "to_currency", "rate"]
        labels = {"from_currency": "1 of (currency)", "to_currency": "Is worth (currency)", "rate": "Rate"}
        help_texts = {"rate": "e.g. 1 EUR = 1.09 USD. Leave the ECB's daily rates alone by adding none."}

    def __init__(self, *args, trip=None, **kwargs):
        super().__init__(*args, **kwargs)
        if trip is not None:  # every currency the trip uses, home first (E4); the budget page passes it
            codes = currencies.used_codes(trip) if not hasattr(trip, "_used_codes") else trip._used_codes
            trip._used_codes = codes  # one lookup for the whole formset
            for name in ("from_currency", "to_currency"):
                currencies.setup(self, name, trip, codes=codes)

    def clean(self):
        data = super().clean()
        for name in ("from_currency", "to_currency"):
            value = (data.get(name) or "").strip().upper()
            if value and (len(value) != 3 or not value.isalpha()):
                self.add_error(name, "A three-letter currency code, such as EUR.")
            data[name] = value
        if data.get("from_currency") and data.get("from_currency") == data.get("to_currency"):
            self.add_error("to_currency", "Pick a different currency.")
        return data


TripRateFormSet = inlineformset_factory(Trip, TripRate, form=TripRateForm, extra=1, can_delete=True)

# ---------------------------------------------------------------------------
# Per-day forms
#
# A day owns its meals and sections, so it gets its own pages rather than more
# tables on the trip edit page. The trip is passed in rather than exposed as a
# form field: a ``day`` field here would be a value a post could point at a
# different trip, exactly like the formset's parent FK that is never rendered.
# ---------------------------------------------------------------------------


class DayForm(SyncsTripCitiesMixin, forms.ModelForm):
    """One day of a trip.

    Blank ``travelers`` means the whole group is together, which is the common
    case and needs no input — that is why the field is not required. The choice
    list is narrowed to the trip's own travelers so a roster naming a stranger
    is not selectable at all.
    """

    class Meta:
        model = Day
        # No day number (shift-and-reorder DR3): the days are numbered by date (``day_fit.renumber``) after any change.
        fields = ["date", "city", "theme", "meals_included", "travelers"]
        widgets = {
            "travelers": forms.SelectMultiple(attrs={"size": 6}),
            "date": DateInput(styled=False),
        }

    def __init__(self, *args, trip=None, **kwargs):
        super().__init__(*args, **kwargs)
        if trip is None:
            return
        self.trip = trip
        if "travelers" in self.fields:
            self.fields["travelers"].queryset = trip.travelers.all()
        if "city" in self.fields:
            # The trip's own cities first, then every other catalogue city (E5); one from
            # elsewhere joins the trip's cities on save.
            _leg_city_fields(self, trip, names=("city",))
            self.fields["city"].help_text = (
                "Where you spend the day (Munich for Oktoberfest, even if you sleep in Augsburg). "
                "Days a stay covers are filled in from its city when blank; change day trips here. "
                "Add the trains, flights or drives with + Leg above."
            )
        # A new date must be free and inside the trip (DR3); a clash points at Reorder days.
        self.old_date = self.instance.date if self.instance.pk else None
        self.date_problem = None

    def clean(self):
        cleaned_data = super().clean()
        trip = getattr(self, "trip", None)
        validate_day_roster(trip, cleaned_data.get("travelers"))

        new = cleaned_data.get("date")
        if trip is not None and new and new != getattr(self, "old_date", None):
            from .reschedule import move_day_check

            problem = move_day_check(trip, new, exclude_pk=self.instance.pk)
            if problem:
                self.date_problem, text = problem
                if not self.instance.pk and self.date_problem == "clash":
                    text = text.split(". To swap")[0] + "."
                self.add_error("date", text)
        return cleaned_data


def catalogue_places(trip, food_first=False):
    """Approved catalogue places in the trip's cities, for an item's Place select (site roadmap R18;
    the same rule as day activities). ``food_first`` puts Food & drink places first, for meals."""
    from apps.approval_system.models import ApprovalStatus

    cities = list(trip.cities.values_list("pk", flat=True)) if trip else []
    if not cities:
        return POI.objects.none()
    places = POI.objects.filter(city_id__in=cities, approval_status=ApprovalStatus.APPROVED).select_related("city")
    if food_first:
        places = places.annotate(not_food=Case(When(poi_type_id="food", then=Value(1)), default=Value(2)))
        return places.order_by("not_food", "name")
    return places.order_by("name")


def catalogue_activities(trip):
    """Published activities in the trip's cities, or country-wide ones (no city) in their countries."""
    from apps.activities.models import Activity

    cities = list(trip.cities.values_list("pk", "country_id")) if trip else []
    if not cities:
        return Activity.objects.none()
    return (
        Activity.get_public_activities()
        .filter(
            Q(city_id__in=[c for c, _ in cities]) | Q(city__isnull=True, country_id__in={k for _, k in cities if k})
        )
        .select_related("city", "country")
        .order_by("name")
    )


def catalogue_events(trip):
    """Published events whose dates overlap the trip (catalogue-notes N4), the ones in its cities first."""
    from apps.approval_system.models import ApprovalStatus
    from apps.events.models import Event

    if trip is None or not trip.start_date or not trip.end_date:
        return Event.objects.none()
    cities = list(trip.cities.values_list("pk", flat=True))
    events = (
        Event.objects.filter(approval_status=ApprovalStatus.APPROVED, start_date__lte=trip.end_date)
        .filter(Q(end_date__gte=trip.start_date) | Q(end_date__isnull=True, start_date__gte=trip.start_date))
        .select_related("city")
    )
    return events.annotate(elsewhere=Case(When(city_id__in=cities, then=Value(0)), default=Value(1))).order_by(
        "elsewhere", "start_date", "name"
    )


def _event_label(event):
    when = event.start_date.strftime("%b %-d")
    return f"{event.name} · {when}" + (f" · {event.city.name}" if event.city_id else "")


def _place_label(poi):
    return f"{poi.name} · {poi.city.name}" if poi.city_id else poi.name


def _setup_catalogue_fields(form, trip, food_first=False):
    """Limit a form's ``poi`` (and ``activity``) selects to the trip's cities."""
    form.fields["poi"].queryset = catalogue_places(trip, food_first)
    form.fields["poi"].label_from_instance = _place_label
    form.fields["poi"].help_text = (
        "Optional: the catalogue place, when it's in one of this trip's cities."
        if trip and trip.cities.exists()
        else "Add cities to the trip to link a catalogue place."
    )
    if "activity" in form.fields:
        form.fields["activity"].queryset = catalogue_activities(trip)
        form.fields["activity"].label_from_instance = lambda a: (
            f"{a.name} · {a.city.name if a.city_id else a.country.name}" if (a.city_id or a.country_id) else a.name
        )
        form.fields["activity"].help_text = "Optional: the catalogue activity this is about."
    if "event" in form.fields:
        form.fields["event"].queryset = catalogue_events(trip)
        form.fields["event"].label_from_instance = _event_label
        form.fields["event"].help_text = "Optional: the dated event this is about (events during the trip)."


class MealForm(CostFieldsMixin, BlankOrderFallbackMixin, forms.ModelForm):
    """One restaurant or food stop on a day. ``poi`` links a notable one to the catalogue (R18)."""

    class Meta:
        model = Meal
        fields = [
            "name",
            "meal_type",
            "reserved_time",
            "cuisine",
            "price_range",
            "why_recommended",
            "reservation_notes",
            "poi",
            "est_cost",
            "cost_basis",
            "order",
        ]
        widgets = {
            "why_recommended": forms.Textarea(attrs={"rows": 2}),
            "reservation_notes": forms.Textarea(attrs={"rows": 2}),
            "reserved_time": TimeInput(styled=False),
        }
        help_texts = {"reserved_time": "A booked table's time: the meal joins the day's timeline. Blank: a food idea."}

    def __init__(self, *args, trip=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["order"].required = False
        # price_range is blank=True on the model ("" for "no band"), so an
        # unset meal is not forced to invent a price.
        self.fields["price_range"].required = False
        if trip is None and self.instance.day_id:
            trip = self.instance.day.trip
        _setup_catalogue_fields(self, trip, food_first=True)
        self.setup_cost("meal", "est_cost")


MealFormSet = inlineformset_factory(Day, Meal, form=MealForm, extra=1, can_delete=True)


# ---------------------------------------------------------------------------
# Section payloads
#
# `Section.content` is a JSON blob whose shape varies by `section_type`, so one
# form cannot validate it — and it must not. A logistics table's `rows` are a
# list of lists; a note's `paragraphs` is a list of strings. Validating all of
# them at once would mean either rejecting shapes that are legitimate for some
# type, or accepting anything and calling it validation.
#
# So there is one form per type, chosen by `section_type`, and each knows both
# how to read its payload out of the JSON and how to write itself back.
#
# Every one of them is a plain `Form`, not a `ModelForm`. `content` is the field
# being edited, and going through the model would mean a `clean_content()` that
# has to guess the type, which is the thing being avoided here.
# ---------------------------------------------------------------------------


class PayloadForm(forms.Form):
    """Base for the per-type payload editors.

    Subclasses declare ``fields`` and implement ``to_content()``. The base owns
    the part that is easy to get wrong: turning the stored JSON into initial
    values and back again, losslessly.

    **Round-tripping is the point.** `content` is written by importers that know
    more than the UI does, so it can legitimately carry keys no form here has a
    field for — a `note`, a `booking_url`, a field added by a later parser. A
    form that rebuilt the dict from its own fields would silently drop those on
    the first save, so ``to_content`` starts from the stored dict and overwrites
    only the keys it actually manages.
    """

    #: Keys this form reads and writes. Anything else in `content` is preserved
    #: untouched, which is what makes editing a section safe.
    payload_keys: tuple = ()

    def __init__(self, *args, content=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.stored = dict(content or {})
        if not self.is_bound:
            for name, value in self.initial_from_content(self.stored).items():
                self.initial.setdefault(name, value)

    def initial_from_content(self, content):
        """Map stored JSON onto initial values. Subclasses override."""
        return {}

    def to_content(self):
        """Build the new payload: stored keys preserved, managed keys replaced."""
        content = dict(self.stored)
        content.update(self.managed_content())
        return content

    def managed_content(self):
        """The payload built from the form's cleaned data. Subclasses override."""
        return {}


def _lines_to_list(raw):
    """One item per line, blanks dropped.

    Blank interior lines are dropped rather than becoming empty bullets: a stray
    newline is a formatting slip, and an empty `<li>` in the detail page is a
    visible artifact that the reader cannot tell was ever meant to be there.
    Trailing whitespace is stripped from each item.
    """
    return [line.strip() for line in (raw or "").splitlines() if line.strip()]


def _list_payload(content, key, value):
    """Set a list-valued payload key without inventing one.

    If the key was already stored it is always written, even when the list is now
    empty — the reader cleared it, and leaving the old rows behind would be
    worse than storing `[]`.

    If the key was *not* stored and the list is empty it is left absent. The
    importers omit optional keys when there is nothing to put in them, so writing
    `"highlights": []` would change the payload of a section nobody edited.
    """
    if key in content or value:
        content[key] = value
    return content


def _list_to_lines(items):
    return "\n".join(items or [])


#: Cells within a logistics-table row are separated by this. Chosen because it is
#: typeable; a tab would be the spreadsheet convention but is invisible in a
#: textarea and effectively impossible to enter by hand with no JavaScript to
#: build the row for you. No cell in the imported data contains one.
ROW_CELL_SEPARATOR = "|"


class NotePayloadForm(PayloadForm):
    """A note (day-first plan P3): the page's one kind of text on a day. The heading is the section's
    title (``SectionForm``); a tone makes it stand out like the old callouts."""

    TONES = (("", "None"), ("tip", "Tip"), ("warning", "Warning"), ("critical", "Critical"))
    tone = forms.ChoiceField(
        choices=TONES, required=False, help_text="Tip, Warning and Critical stand out on the page and in the booklet."
    )
    paragraphs = forms.CharField(
        label="Text",
        required=False,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text="One paragraph per line. Start a line with • for a bullet.",
    )

    payload_keys = ("tone", "paragraphs")

    def initial_from_content(self, content):
        return {"tone": content.get("tone", ""), "paragraphs": _list_to_lines(content.get("paragraphs"))}

    def managed_content(self):
        return {"tone": self.cleaned_data["tone"], "paragraphs": _lines_to_list(self.cleaned_data["paragraphs"])}


class LogisticsTablePayloadForm(PayloadForm):
    """The two-list table: ``columns`` then ``rows``.

    A table is the one payload that genuinely does not fit a fixed set of form
    fields, because its width varies — the imported data has 2-, 3- and 4-column
    tables, and the column *names* differ per table too. Rendering a column
    header per row would mean a form whose field names depend on the row, which
    is not something a POST can describe.

    So both halves are textareas with a stated format, and the row/column counts
    are checked against each other. The mismatch is caught rather than rendered:
    a logistics table whose rows are misaligned is worse than one that refused to
    save, because it looks fine and reads wrong.
    """

    columns = forms.CharField(
        label="Columns",
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=(
            "One column name per line — these are the table's headers, so a rename here changes every row's header."
        ),
    )
    rows = forms.CharField(
        label="Rows",
        widget=forms.Textarea(attrs={"rows": 8}),
        help_text=(
            "One row per line, cells separated by a “|”. Every row needs exactly as many cells as there are columns."
        ),
    )

    payload_keys = ("columns", "rows")

    def initial_from_content(self, content):
        return {
            "columns": _list_to_lines(content.get("columns")),
            "rows": "\n".join(ROW_CELL_SEPARATOR.join(str(cell) for cell in row) for row in content.get("rows") or []),
        }

    def managed_content(self):
        columns = _lines_to_list(self.cleaned_data["columns"])
        rows = [
            [cell.strip() for cell in line.split(ROW_CELL_SEPARATOR)]
            for line in (self.cleaned_data["rows"] or "").splitlines()
            if line.strip()
        ]
        return _list_payload({"columns": columns}, "rows", rows)

    def clean(self):
        cleaned_data = super().clean()
        columns = _lines_to_list(cleaned_data.get("columns"))
        raw_rows = cleaned_data.get("rows") or ""

        # Report per row, naming the row number, because "one of your rows is
        # wrong" is not actionable when there are thirty of them.
        for index, line in enumerate(raw_rows.splitlines(), start=1):
            if not line.strip():
                continue
            count = len(line.split(ROW_CELL_SEPARATOR))
            if count != len(columns):
                self.add_error(
                    "rows",
                    f"Row {index} has {count} cell(s) but the table has "
                    f"{len(columns)} column(s). Separate every cell with "
                    f"“{ROW_CELL_SEPARATOR}”.",
                )
        return cleaned_data


class TravelPayloadForm(LogisticsTablePayloadForm):
    """A ``travel`` section: an optional intro and optional *reference* rows (Bayern Ticket
    price, what a pass covers). Its legs are TransportLegs placed here
    (``TransportLeg.section``), edited as legs, never as rows."""

    intro = forms.CharField(
        label="Intro",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Optional line above the legs.",
    )

    payload_keys = ("intro", "columns", "rows")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["columns"].required = False
        self.fields["rows"].required = False
        self.fields["columns"].help_text = "Only for reference rows (prices, what a ticket covers): one name per line."
        rows = self.fields["rows"]
        rows.help_text = (
            "Reference rows, cells separated by “|”. The legs themselves are added on the trip page and edited as legs."
        )
        self.order_fields(["intro", "columns", "rows"])

    def initial_from_content(self, content):
        initial = super().initial_from_content(content)
        initial["intro"] = content.get("intro", "")
        return initial

    def managed_content(self):
        content = {}
        intro = (self.cleaned_data.get("intro") or "").strip()
        if intro or "intro" in self.stored:
            content["intro"] = intro
        columns = _lines_to_list(self.cleaned_data.get("columns"))
        rows = [
            [cell.strip() for cell in line.split(ROW_CELL_SEPARATOR)]
            for line in (self.cleaned_data.get("rows") or "").splitlines()
            if line.strip()
        ]
        if columns or "columns" in self.stored:
            content["columns"] = columns
        return _list_payload(content, "rows", rows)


#: `section_type` -> payload form. The one place that knows the mapping, so the
#: views and the templates cannot disagree about which form edits which type.
SECTION_PAYLOAD_FORMS = {
    Section.Type.LOGISTICS_TABLE: LogisticsTablePayloadForm,
    Section.Type.TRAVEL: TravelPayloadForm,
    Section.Type.NOTE: NotePayloadForm,
}


def section_payload_form(section_type, *args, content=None, **kwargs):
    """Build the payload form for a section type, or None if it is unknown.

    Returning ``None`` for an unrecognised type is what lets the app stay useful
    against content the importers wrote ahead of it: the row is readable and
    reportable as uneditable rather than a 500 from a missing dict key.
    """
    form_class = SECTION_PAYLOAD_FORMS.get(section_type)
    if form_class is None:
        return None
    return form_class(*args, content=content, **kwargs)


class SectionForm(InOptionMixin, SyncsTripCitiesMixin, BlankOrderFallbackMixin, forms.ModelForm):
    """The relational half of a ``Section``: title, icon, order.

    ``section_type`` and ``content`` are deliberately absent. The type is chosen
    once, when the section is created, because the payload form is chosen from
    it and changing it later would mean reinterpreting the payload; and the
    payload is edited by the type-specific form, not here.

    Excluding ``content`` also keeps this form from writing it. A
    ``ModelForm`` with ``content`` in ``fields`` would save the instance's
    current value, which is correct today and quietly wrong the first time
    someone edits the title of a section whose payload came from a parser.
    """

    class Meta:
        model = Section
        fields = ["title", "icon", "poi", "activity", "event", "order", "option"]
        widgets = {"icon": forms.TextInput(attrs={"placeholder": "emoji or short label", "autocomplete": "off"})}

    def __init__(self, *args, trip=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["order"].required = False
        if trip is None and self.instance.day_id:
            trip = self.instance.day.trip
        _setup_catalogue_fields(self, trip)
        self.setup_option(trip, self.instance.day if self.instance.day_id else None)


class CommentForm(forms.ModelForm):
    """The body of a comment.

    Only ``body``. ``author`` comes from the session and ``content_type`` /
    ``object_id`` from the URL, so neither is a field here — a form field for the
    target would be a value to trust, and a hand-written POST could then attach
    a comment to a trip the poster cannot see.
    """

    class Meta:
        model = Comment
        fields = ["body"]
        widgets = {
            "body": forms.Textarea(
                attrs={
                    "rows": 4,
                    "placeholder": "Add a comment for the group",
                }
            )
        }

    def __init__(self, *args, **kwargs):
        self.target = kwargs.pop("target", None)
        super().__init__(*args, **kwargs)
        self.fields["body"].widget.attrs.setdefault("rows", 4)
        # Not required, so that ``clean_body`` is the thing that reports an empty
        # comment. A required field strips its value before ``clean_<field>`` ever
        # runs, so whitespace-only text would come back as Django's generic "This
        # field is required" rather than saying what is actually wrong.
        self.fields["body"].required = False

    def clean_body(self):
        """Reject whitespace-only text.

        ``Model.save`` strips the body, so without this a comment of " " would
        pass validation and save as an empty row that renders as nothing. A
        comment with no words in it is a mis-click, not a comment.
        """
        body = (self.cleaned_data.get("body") or "").strip()
        if not body:
            raise forms.ValidationError("Write something first.")
        return body

    def save(self, commit=True, *, author=None, target=None):
        """Attach the comment, then save.

        The target is a keyword argument rather than form data on purpose: it
        comes from the URL, resolved by the view through the same visibility
        check as reading the thing being commented on.
        """
        comment = super().save(commit=False)
        if author is not None:
            comment.author = author
        target = target if target is not None else self.target
        if target is not None:
            comment.content_object = target
        if commit:
            comment.save()
            self.save_m2m()
        return comment


# ---------------------------------------------------------------------------
# A person's own travel profile
# ---------------------------------------------------------------------------

#: An ISO date input. ``format`` is what makes a stored value show up again:
#: the browser's date control only accepts ``YYYY-MM-DD``.
ISO_DATE_INPUT = DateInput(styled=False)


class TravelerProfileForm(forms.ModelForm):
    """The signed-in person's own traveler row.

    ``name`` and ``user`` are not fields. The name is the roster's identity —
    renaming it renames the person on every trip they are on, which is a staff
    decision (see "Travelers and accounts" in docs/architecture/README.md) — and the account link
    is never something a form may set. A posted ``name`` is simply ignored.
    """

    class Meta:
        model = Traveler
        fields = (
            "seat_preference",
            "cabin_preference",
            "bed_preference",
            "meal_preference",
            "home_airport",
            "dietary_notes",
            "mobility_notes",
            "known_traveler_number",
            "redress_number",
            "passport_country",
            "passport_number",
            "passport_expires",
        )
        widgets = {
            "dietary_notes": forms.Textarea(attrs={"rows": 3}),
            "mobility_notes": forms.Textarea(attrs={"rows": 3}),
            "passport_expires": ISO_DATE_INPUT,
        }

    #: The page renders the form in these groups, so the template does not
    #: hard-code field names and a new field lands in a section by being added
    #: here.
    PREFERENCE_FIELDS = (
        "seat_preference",
        "cabin_preference",
        "bed_preference",
        "meal_preference",
        "home_airport",
        "dietary_notes",
        "mobility_notes",
    )
    DOCUMENT_FIELDS = (
        "known_traveler_number",
        "redress_number",
        "passport_country",
        "passport_number",
        "passport_expires",
    )

    def field_group(self, names):
        return [self[name] for name in names]

    @property
    def preference_fields(self):
        return self.field_group(self.PREFERENCE_FIELDS)

    @property
    def document_fields(self):
        return self.field_group(self.DOCUMENT_FIELDS)

    def clean_home_airport(self):
        return self.cleaned_data["home_airport"].strip().upper()

    def clean_passport_country(self):
        return self.cleaned_data["passport_country"].strip().upper()


# The catalogue's program types -> this model's kinds (site roadmap R11).
CATALOGUE_KIND = {
    "airline": "airline",
    "hotel": "hotel",
    "car_rental": "car_rental",
    "credit_card": "credit_card",
    "train": "rail",
    "cruise": "other",
    "other": "other",
}


class RewardsMembershipForm(forms.ModelForm):
    """One loyalty program on the travel profile. Pick it from the catalogue (fills the name and
    kind) or type the name; either way the name is kept (site roadmap R11)."""

    class Meta:
        model = RewardsMembership
        fields = ("catalogue_program", "kind", "program", "member_number", "tier", "expires", "notes")
        widgets = {
            "expires": ISO_DATE_INPUT,
            "notes": forms.Textarea(attrs={"rows": 2}),
        }
        help_texts = {"catalogue_program": "Optional: pick it here, or type the name below."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.rewards.models import RewardsProgram

        self.fields["catalogue_program"].queryset = RewardsProgram.objects.filter(is_active=True).order_by(
            "company", "name"
        )
        self.fields["catalogue_program"].label_from_instance = lambda p: (
            p.name if p.company.lower() in p.name.lower() else f"{p.company} {p.name}"
        )
        self.fields["program"].required = False

    def clean(self):
        data = super().clean()
        chosen = data.get("catalogue_program")
        if chosen and not data.get("program"):
            data["program"] = self.fields["catalogue_program"].label_from_instance(chosen)[:120]
            if not self.instance.pk:
                data["kind"] = CATALOGUE_KIND.get(chosen.program_type, data.get("kind") or "other")
        if not data.get("program") and (data.get("member_number") or chosen):
            self.add_error("program", "Pick a program from the catalogue or type its name.")
        return data


RewardsMembershipFormSet = inlineformset_factory(
    Traveler,
    RewardsMembership,
    form=RewardsMembershipForm,
    extra=1,
    can_delete=True,
)


class TripExpenseForm(forms.ModelForm):
    """One cost on a trip; payer and sharers come from the trip's travellers."""

    class Meta:
        model = TripExpense
        fields = ["description", "category", "amount", "currency", "spent_on", "day", "paid_by", "shared_with", "notes"]
        labels = {"spent_on": "Date", "paid_by": "Paid by", "shared_with": "Split between"}
        widgets = {
            "spent_on": DateInput(styled=False),
            "shared_with": forms.CheckboxSelectMultiple,
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, trip, **kwargs):
        super().__init__(*args, **kwargs)
        self.trip = trip
        travelers = trip.travelers.order_by("name")
        self.fields["paid_by"].queryset = travelers
        self.fields["shared_with"].queryset = travelers
        self.fields["shared_with"].help_text = "Leave all unticked to split it among everyone on the trip."
        self.fields["day"].queryset = trip.days.order_by("day_number")
        self.fields["day"].required = False
        # Home + the day's local currency, else the trip's (E4).
        currencies.setup(
            self,
            "currency",
            trip,
            [self.instance.day.city_id] if self.instance.day_id else [],
            given_initial="currency" in (kwargs.get("initial") or {}),
        )
        # What it paid for (budget-estimates B3), optional: a booking, or a journey, stay, activity or meal.
        choices, self.for_items = expense_for_choices(trip)
        self.fields["paid_for"] = forms.ChoiceField(
            required=False,
            label="For",
            choices=[("", "Nothing in particular")] + choices,
            help_text="The booking or item it paid for: the Plan then shows it as paid there.",
        )
        if "paid_for" not in self.initial and self.instance.for_type_id and self.instance.for_id:
            self.initial["paid_for"] = f"{_for_kind(self.instance.for_type.model)}-{self.instance.for_id}"

    def save(self, commit=True):
        expense = super().save(commit=False)
        expense.trip = self.trip
        expense.set_for(self.for_items.get(self.cleaned_data.get("paid_for") or ""))
        if commit:
            expense.save()
            self.save_m2m()
        return expense


_FOR_MODEL_KIND = {
    "transportleg": "leg",
    "lodging": "stay",
    "tripactivity": "activity",
    "meal": "meal",
    "confirmation": "confirmation",
}


def _for_kind(model_name):
    return _FOR_MODEL_KIND.get(model_name, model_name)


def expense_for_choices(trip):
    """(choices, items) for an expense's **For** (B3): the trip's bookings, then its journeys, stays and activities by
    day (``cover_choices``), then its meals; ``items`` maps each key (``confirmation-5``, ``leg-12``, ``meal-3``) to it."""

    groups, items = [], {}
    bookings = []
    for confirmation in trip.confirmations.order_by("pk"):
        key = f"confirmation-{confirmation.pk}"
        items[key] = confirmation
        bookings.append(
            (key, f"{confirmation.confirmation_number}" + (f" · {confirmation.label}" if confirmation.label else ""))
        )
    if bookings:
        groups.append(("Bookings", bookings))
    cover, cover_items = cover_choices(trip)
    groups += cover
    items.update(cover_items)
    meals = []
    for meal in Meal.objects.filter(day__trip=trip).select_related("day").order_by("day__date", "order", "pk"):
        key = f"meal-{meal.pk}"
        items[key] = meal
        meals.append((key, f"Day {meal.day.day_number}: {meal.name}"))
    if meals:
        groups.append(("Meals", meals))
    return groups, items


class LegProposalForm(forms.Form):
    """One travel row of a logistics table, reviewed as a leg (``travel_tables``): linked to
    the day's existing leg when it already is one, else a planned leg to create."""

    include = forms.BooleanField(required=False, label="Make this leg")
    section = forms.IntegerField(widget=forms.HiddenInput)
    row = forms.IntegerField(widget=forms.HiddenInput)
    date = forms.DateField(widget=DateInput(styled=False))
    mode = forms.ChoiceField(choices=TransportLeg.Mode.choices)
    origin = forms.CharField(max_length=120, label="From")
    origin_city = forms.ModelChoiceField(queryset=City.objects.none(), required=False, label="From city")
    destination = forms.CharField(max_length=120, label="To")
    destination_city = forms.ModelChoiceField(queryset=City.objects.none(), required=False, label="To city")
    operator = forms.CharField(max_length=120, required=False)
    duration = forms.CharField(
        max_length=40, required=False, label="Rough time", help_text='e.g. "45 min", "2 h 30 min"'
    )
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, cities=None, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("origin_city", "destination_city"):
            self.fields[name].queryset = cities if cities is not None else _city_choices()
            self.fields[name].label_from_instance = str

    def clean_duration(self):
        from .logistics import rough_duration

        text = self.cleaned_data["duration"].strip()
        if not text:
            return None
        value = rough_duration(text)
        if value is None:
            raise forms.ValidationError('Write it like "45 min" or "2 h 30 min", or leave it blank.')
        return value


LegProposalFormSet = formset_factory(LegProposalForm, extra=0)


class LegEditForm(MoreDetailsMixin, InOptionMixin, TransportLegForm):
    """One leg on its own page (``trips:leg_edit``): everything the formset row has, plus
    where on its day it's shown (``section``: a travel section of the leg's day) and its
    order among same-day legs without times."""

    cost_split = True
    MORE = (
        "origin_timezone",
        "destination_timezone",
        "est_duration",
        "order",
        "cost_basis",
        "cost_people",
        "notes",
        "no_booking",
        "section",
        "option",
    )
    #: Filled in from the cities, so they'd always be "filled": not listed in the summary.
    MORE_UNLISTED = ("order", "origin_timezone", "destination_timezone")
    #: Its own closed fold, "Also add the return trip" (short-forms F1).
    RETURN = "Return trip"

    #: Fieldsets for the template: (heading, field names).
    GROUPS = (
        ("Route", ("origin", "origin_city", "destination", "destination_city", "mode")),
        (
            "Schedule",
            (
                "date",
                "departure_local",
                "duration_minutes",
                "origin_timezone",
                "arrival_local",
                "destination_timezone",
                "est_duration",
                "order",
            ),
        ),
        (
            "Details",
            ("operator", "service_number", "cost", "currency", "cost_basis", "cost_people", "notes", "no_booking"),
        ),
        ("Placement", ("section", "option")),
        (
            "Return trip",
            (
                "add_return",
                "return_date",
                "return_departure_local",
                "return_duration_minutes",
                "return_arrival_local",
                "same_booking",
            ),
        ),
    )

    class Meta(TransportLegForm.Meta):
        fields = TransportLegForm.Meta.fields + ["section", "order", "option", "no_booking"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        leg = self.instance
        day_sections = Section.objects.none()
        if leg.trip_id and leg.date:
            day_sections = Section.objects.filter(
                day__trip_id=leg.trip_id, day__date=leg.date, section_type=Section.Type.TRAVEL
            ).select_related("day")
        self.fields["section"].queryset = day_sections
        self.fields["section"].required = False
        self.fields["section"].empty_label = "This day's “Getting around” block"
        self.fields["section"].label = "Shown on its day under"
        self.fields["section"].label_from_instance = lambda sec: f"Day {sec.day.day_number}: {sec.title or 'Travel'}"
        self.fields["order"].help_text = "Order among this day's legs that have no times yet (lower first)."
        trip = leg.trip if leg.trip_id else None
        self.setup_option(trip, trip.days.filter(date=leg.date).first() if trip and leg.date else None)

    def grouped(self):
        """[(heading, [bound fields])] for the up-front fieldsets: names this form lacks, the folded ones
        (``MORE``) and the return trip skipped."""
        folded = set(self.more_names)
        return [
            (heading, [self[name] for name in names if name in self.fields and name not in folded])
            for heading, names in self.GROUPS
            if heading != self.RETURN
        ]

    def grouped_more(self):
        """[(heading, [bound fields])] for the **More details** fold, in the fieldsets' order."""
        folded = set(self.more_names)
        groups = [
            (heading, [self[name] for name in names if name in folded])
            for heading, names in self.GROUPS
            if heading != self.RETURN
        ]
        return [(heading, fields) for heading, fields in groups if fields]

    def return_fields(self):
        names = dict(self.GROUPS)[self.RETURN]
        return [self[name] for name in names if name in self.fields]

    @property
    def return_open(self):
        """The return-trip fold opens when it was asked for (and the page came back) or one of its fields erred."""
        fields = self.return_fields()
        return self.is_bound and (
            bool(self.data.get(self.add_prefix("add_return"))) or any(field.errors for field in fields)
        )


class LegQuickAddForm(forms.Form):
    """A planned leg typed like a table row, from a day on the trip page."""

    origin = forms.CharField(max_length=120, label="From")
    destination = forms.CharField(max_length=120, label="To")
    mode = forms.ChoiceField(choices=TransportLeg.Mode.choices, initial=TransportLeg.Mode.TRAIN)
    est_duration = RoughDurationField(label="~Duration", help_text="")
    notes = forms.CharField(max_length=500, required=False, label="Note")
    section = forms.IntegerField(required=False, widget=forms.HiddenInput)


class ConfirmationEditForm(forms.ModelForm):
    """A booking reference's own details (``trips:confirmation_edit``). What it covers is
    attached from each item (``trips:item_confirmations``), the way comments are; the
    travellers offered are this trip's only."""

    class Meta:
        model = Confirmation
        fields = [
            "confirmation_number",
            "provider",
            "label",
            "url",
            "booked_on",
            "cost",
            "currency",
            "notes",
            "travelers",
        ]
        labels = {"confirmation_number": "Confirmation number", "travelers": "Who's on it"}
        help_texts = {
            "label": "Optional: blank shows what it covers, e.g. “BWI→ATL, ATL→ABQ · Sat Sep 12”.",
            "travelers": "Leave empty when it covers everyone on these items.",
        }
        widgets = {
            "booked_on": DateInput(styled=False),
            "notes": forms.Textarea(attrs={"rows": 2}),
            "travelers": forms.CheckboxSelectMultiple,
        }

    def __init__(self, *args, trip, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["travelers"].queryset = trip.travelers.all()
        # Home + the local currencies of what it covers, else the trip's (E4).
        currencies.setup(self, "currency", trip, currencies.confirmation_city_ids(self.instance))


class TripActivityForm(MoreDetailsMixin, CostFieldsMixin, InOptionMixin, SyncsTripCitiesMixin, forms.ModelForm):
    """An activity on a day (``trips:activity_new`` / ``activity_edit``): a tour, timed entry,
    ticket, table or car hire. The place is a catalogue POI in one of the trip's cities (else
    typed), the travellers are the trip's own."""

    cost_split = True
    MORE = ("provider", "cost_basis", "cost_people", "notes", "no_booking", "order", "option")

    class Meta:
        model = TripActivity
        fields = [
            "kind",
            "title",
            "provider",
            "start_time",
            "end_time",
            "poi",
            "event",
            "place_text",
            "travelers",
            "est_cost",
            "currency",
            "cost_basis",
            "cost_people",
            "notes",
            "no_booking",
            "order",
            "option",
        ]
        widgets = {
            "start_time": TimeInput(styled=False),
            "end_time": TimeInput(styled=False),
            "travelers": forms.CheckboxSelectMultiple,
            "notes": forms.Textarea(attrs={"rows": 3}),
        }
        labels = {"travelers": "Who's going", "est_cost": "Estimated cost"}
        help_texts = {
            "travelers": "Leave empty when it's everyone on the day.",
            "order": "Sorts activities without a time; leave at 0 unless you care.",
        }

    def __init__(self, *args, trip, **kwargs):
        super().__init__(*args, **kwargs)
        self.setup_option(trip, self.instance.day if self.instance.day_id else None)
        from apps.approval_system.models import ApprovalStatus

        cities = list(trip.cities.values_list("pk", flat=True))
        self.fields["poi"].queryset = (
            (
                POI.objects.filter(city_id__in=cities, approval_status=ApprovalStatus.APPROVED)
                .select_related("city")
                .order_by("name")
            )
            if cities
            else POI.objects.none()
        )
        self.fields["poi"].label_from_instance = lambda poi: (
            f"{poi.name} · {poi.city.name}" if poi.city_id else poi.name
        )
        self.fields["poi"].help_text = (
            "Places in this trip's cities."
            if cities
            else "Add cities to the trip to pick a catalogue place; or type it below."
        )
        self.fields["travelers"].queryset = trip.travelers.all()
        self.fields["order"].required = False
        self.fields["event"].queryset = catalogue_events(trip)  # N4: a booking for a dated event
        self.fields["event"].label_from_instance = _event_label
        self.fields["event"].help_text = "Optional: the catalogue event this is for, e.g. Oktoberfest 2027."
        # Home + the place's (else the day's) local currency (E4).
        currencies.setup(
            self,
            "currency",
            trip,
            currencies.activity_city_ids(self.instance),
            given_initial="currency" in (kwargs.get("initial") or {}),
        )
        # Cost, Currency, Cost is and People drawn together (B1). Without this the page hid them, and saving it
        # stored a blank currency (blank-currencies CU1).
        self.setup_cost("activity", "est_cost")

    def clean_order(self):
        return self.cleaned_data.get("order") or 0


class AddConfirmationForm(forms.Form):
    """Add a confirmation from an item (``trips:item_confirmations``): a number the trip
    already has links the item to that record; a new one makes it."""

    confirmation_number = forms.CharField(max_length=60, label="Confirmation number")
    provider = forms.CharField(max_length=120, required=False, help_text="Only used for a new number.")
    label = forms.CharField(max_length=200, required=False, help_text="Optional, for a new number.")


def share_choices(*forms_or_formsets):
    """Load each distinct model-select's options once for a whole page (site roadmap R23).

    A ModelChoiceField re-runs its queryset every time it renders, so Edit trip's formsets (a leg, stay,
    day, activity and city picker on every row) cost one query per row per select — 177 on a 17-day trip.
    Fields with the same queryset and label get the same evaluated list; validation on POST still checks
    against the real queryset, so nothing is loosened."""
    lists = {}
    for item in forms_or_formsets:
        forms_ = list(getattr(item, "forms", [item]))
        empty = getattr(item, "empty_form", None) if hasattr(item, "forms") else None
        for form in forms_ + ([empty] if empty is not None else []):
            for field in form.fields.values():
                if not isinstance(field, forms.ModelChoiceField):
                    continue
                label = getattr(field.label_from_instance, "__func__", field.label_from_instance)
                try:
                    sql = str(field.queryset.query)
                except EmptyResultSet:  # e.g. a stay choice's cities on a trip with none yet: nothing to list
                    sql = "empty"
                key = (type(field), sql, label, field.empty_label)
                if key not in lists:
                    lists[key] = list(field.choices)
                field.choices = lists[key]


class RouteStopForm(forms.Form):
    """One stop on the route builder (``trips:trip_route``, day-first plan P1): a city and its nights.
    A row with no city is ignored."""

    city = forms.ModelChoiceField(queryset=City.objects.none(), required=False)
    nights = forms.IntegerField(
        min_value=1, max_value=90, required=False, widget=forms.NumberInput(attrs={"class": "w-20"})
    )

    def __init__(self, *args, trip=None, **kwargs):
        super().__init__(*args, **kwargs)
        _leg_city_fields(self, trip, names=("city",))

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("city") and not cleaned.get("nights"):
            self.add_error("nights", "How many nights?")
        return cleaned


RouteFormSet = formset_factory(RouteStopForm, extra=3)


# ---------------------------------------------------------------------------
# "Choose one" groups (day-first plan, P4)
# ---------------------------------------------------------------------------
class OptionGroupForm(forms.ModelForm):
    """What's being decided on a day: **What is this choice about?** (typed-choices T1) and the fields its
    options share for that kind — nights for a stay, the meal and its time for eating out, start and end
    for something to do, the mode for travel (the page shows only the kind's). Its options are the formset
    below it."""

    #: The group fields each kind uses; the rest are cleared on save so a changed kind leaves no strays.
    KIND_FIELDS = {
        "stay": ("nights",),
        "eat": ("meal_type", "start_time"),
        "do": ("start_time", "end_time"),
        "travel": ("mode", "start_time"),
        "any": ("start_time",),
    }

    class Meta:
        model = OptionGroup
        fields = ["prompt", "kind", "nights", "meal_type", "start_time", "end_time", "mode", "notes", "order"]
        labels = {"start_time": "Time", "end_time": "Until"}
        widgets = {
            "start_time": TimeInput(styled=False),
            "end_time": TimeInput(styled=False),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["order"].required = False
        self.fields["kind"].required = False  # not posted: the choice keeps its kind
        self.fields["kind"].widget.attrs["x-model"] = "kind"  # the page shows the kind's fields (Alpine)

    def clean_order(self):
        return self.cleaned_data.get("order") or 0

    def clean_kind(self):
        return self.cleaned_data.get("kind") or self.instance.kind or OptionGroup.Kind.ANY

    def clean(self):
        cleaned = super().clean()
        keep = self.KIND_FIELDS.get(cleaned.get("kind") or "any", ())
        for name in ("nights", "meal_type", "start_time", "end_time", "mode"):
            if name not in keep:
                cleaned[name] = "" if name in ("meal_type", "mode") else None
        start, end = cleaned.get("start_time"), cleaned.get("end_time")
        if start and end and end <= start:
            self.add_error("end_time", "Until must be after the time it starts.")
        return cleaned


class OptionForm(MoreDetailsMixin, CostFieldsMixin, forms.ModelForm):
    """One option: a title, notes, a link and an estimated cost, plus what its choice's kind asks for
    (typed-choices T1): a place — a catalogue place, activity, event or city, or typed — for a stay, a meal
    or something to do; a nights override for a stay (whose cost is per night); from / to and a mode for
    travel. Its legs, stays, activities, meals and notes are those items with ``option`` set to it (each item's own
    page)."""

    cost_split = True
    MORE = ("notes", "url", "nights", "mode", "cost_basis", "cost_people", "rooms", "order")

    #: The option fields each kind asks for, besides title, notes, link and cost (always).
    KIND_FIELDS = {
        "stay": ("city", "poi", "place_text", "nights"),
        "eat": ("poi", "place_text"),
        "do": ("poi", "activity", "event", "place_text"),
        "travel": ("from_text", "to_text", "mode"),
        "any": (),
    }
    EXTRA = ("poi", "activity", "event", "city", "place_text", "nights", "from_text", "to_text", "mode")

    class Meta:
        model = Option
        fields = [
            "title",
            "poi",
            "activity",
            "event",
            "city",
            "place_text",
            "nights",
            "from_text",
            "to_text",
            "mode",
            "notes",
            "url",
            "est_cost",
            "currency",
            "cost_basis",
            "cost_people",
            "rooms",
            "order",
        ]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, trip=None, city_ids=(), kind="any", **kwargs):
        super().__init__(*args, **kwargs)
        self.kind = kind or "any"
        self.fields["order"].required = False
        if trip is not None:
            currencies.setup(self, "currency", trip, city_ids)
        else:
            self.fields["currency"].required = False
        wanted = self.KIND_FIELDS.get(self.kind, ())
        for name in self.EXTRA:
            if name not in wanted:
                del self.fields[name]
        pickers = self._pickers(trip)
        if "poi" in self.fields:
            self.fields["poi"].queryset = pickers["food" if self.kind == "eat" else "places"]
            self.fields["poi"].label_from_instance = _place_label
            self.fields["poi"].label = "Catalogue place"
        if "activity" in self.fields:
            self.fields["activity"].queryset = pickers["activities"]
            self.fields["activity"].label = "Catalogue activity"
        if "event" in self.fields:
            self.fields["event"].queryset = pickers["events"]
            self.fields["event"].label_from_instance = _event_label
            self.fields["event"].label = "Catalogue event"
        if "city" in self.fields:
            _leg_city_fields(self, trip, names=("city",))
        self.setup_cost("stay_option" if self.kind == "stay" else "option", "est_cost")

    @staticmethod
    def _pickers(trip):
        """The catalogue querysets, built once per trip object: building one reads the trip's cities, and the
        formset has a form per option (``share_choices`` then loads each list once)."""
        cached = getattr(trip, "_option_pickers", None) if trip is not None else None
        if cached is None:
            cached = {
                "places": catalogue_places(trip),
                "food": catalogue_places(trip, food_first=True),
                "activities": catalogue_activities(trip),
                "events": catalogue_events(trip),
            }
            if trip is not None:
                trip._option_pickers = cached
        return cached

    def clean_order(self):
        return self.cleaned_data.get("order") or 0

    def clean(self):
        cleaned = super().clean()
        linked = [name for name in ("poi", "activity", "event", "city") if cleaned.get(name)]
        if len(linked) > 1:
            raise forms.ValidationError("Link one catalogue item at most: a place, an activity, an event or a city.")
        return cleaned


OptionFormSet = inlineformset_factory(OptionGroup, Option, form=OptionForm, extra=2, can_delete=True)


class SplitForm(forms.Form):
    """Split a "choose one" between travellers (day-first plan P5): one radio row per person on the day
    (``Day.roster``), each placed on exactly one option; at least two options must be taken (one
    option for everyone is a pick). ``tracks()`` gives option → travellers for ``OptionGroup.split``."""

    def __init__(self, *args, group, travelers, **kwargs):
        super().__init__(*args, **kwargs)
        self.group, self.travelers = group, list(travelers)
        self.options = list(group.options.all())
        current = {t.pk: o.pk for o in self.options for t in o.travelers.all()}
        choices = [(o.pk, o.title) for o in self.options]
        for traveler in self.travelers:
            self.fields[f"t{traveler.pk}"] = forms.TypedChoiceField(
                label=traveler.name,
                choices=choices,
                coerce=int,
                widget=forms.RadioSelect,
                initial=current.get(traveler.pk),
                error_messages={"required": f"Choose where {traveler.name} goes."},
            )

    def clean(self):
        cleaned = super().clean()
        if len(self.travelers) < 2:
            raise forms.ValidationError("A split needs at least two people on the day.")
        if not self.errors and len(set(cleaned.values())) < 2:
            raise forms.ValidationError("Everyone is on one option: pick it instead of splitting.")
        return cleaned

    def tracks(self):
        by_pk = {o.pk: o for o in self.options}
        tracks = {}
        for traveler in self.travelers:
            tracks.setdefault(by_pk[self.cleaned_data[f"t{traveler.pk}"]], []).append(traveler)
        return tracks

    def rows(self):
        return [(traveler, self[f"t{traveler.pk}"]) for traveler in self.travelers]


class MealPageForm(MoreDetailsMixin, InOptionMixin, MealForm):
    """A meal on its own page (``trips:meal_edit``): the day page's meal fields plus "In option" (P4),
    which the Meals formset leaves out so its rows cost no extra queries."""

    cost_split = True
    MORE = (
        "cuisine",
        "price_range",
        "why_recommended",
        "reservation_notes",
        "cost_basis",
        "cost_people",
        "order",
        "option",
    )

    class Meta(MealForm.Meta):
        fields = MealForm.Meta.fields + ["currency", "cost_people", "option"]

    def __init__(self, *args, trip=None, **kwargs):
        super().__init__(*args, trip=trip, **kwargs)
        trip = trip or (self.instance.day.trip if self.instance.day_id else None)
        self.setup_option(trip, self.instance.day if self.instance.day_id else None)
        if trip is not None:  # its own currency on its page (the day's Meals formset has amount and basis only)
            currencies.setup(self, "currency", trip, [self.instance.day.city_id if self.instance.day_id else None])
            self.fields["currency"].widget.attrs["data-cost"] = "currency"


class IdeaForm(forms.ModelForm):
    """An idea on the trip's shelf (day-first plan P6): what, why, and what kind of thing it is."""

    class Meta:
        model = TripIdea
        fields = ["title", "notes", "kind_hint"]
        labels = {"title": "Idea", "kind_hint": "What kind of thing"}
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind_hint"].choices = [("", "Not sure yet")] + list(TripIdea.Kind.choices)
