from datetime import date as date_cls

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, ProtectedError, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.activities.models import Activity, ActivityCategory, ActivityTag
from apps.approval_system.models import ApprovalStatus
from apps.core.protect import in_use_message
from apps.core.utils.breadcrumbs import build_breadcrumbs
from apps.locations.models import City, Country, Region

from .forms import EventForm
from .models import Event
from .seo import event_meta


def _visible_event_or_404(request, slug):
    """404 (not 403) for an event this user may not see, so its existence isn't revealed."""
    event = get_object_or_404(
        Event.objects.select_related(
            "category", "city__country", "country", "poi", "created_by", "related_activity", *Event.PICTURE_RELATED
        ),
        slug=slug,
    )
    if not event.is_visible_to(request.user):
        raise Http404
    return event


def event_list(request):
    """Browse approved events (upcoming by default), with filters."""
    today = timezone.now().date()
    events = Event.objects.filter(approval_status=ApprovalStatus.APPROVED).select_related(
        "category", "city__country", "country", *Event.PICTURE_RELATED
    )
    when = request.GET.get("when", "upcoming")
    if when == "past":
        events = events.filter(end_date__lt=today).order_by("-start_date")
    else:
        when = "upcoming"
        events = events.filter(end_date__gte=today).order_by("start_date", "start_time")

    # The Tag select: tags of activities with an event in this list (upcoming or past), counted in events.
    tag = request.GET.get("tag", "")
    tags = ActivityTag.keeping(
        ActivityTag.objects.filter(activities__events__in=events)
        .annotate(n=Count("activities__events", distinct=True))
        .order_by("name"),
        tag,
    )

    activity = None
    if request.GET.get("activity"):
        activity = get_object_or_404(Activity.get_public_activities(), slug=request.GET["activity"])
        events = events.filter(related_activity=activity)
    category = request.GET.get("category")
    if category:
        events = events.filter(category__slug=category)
    if tag:  # an event takes its activity's tags (tags plan TG1); with no activity it never matches
        events = events.filter(related_activity__tags__slug=tag).distinct()
    country = request.GET.get("country")
    if country:
        events = events.filter(Q(city__country__slug=country) | Q(country__slug=country))
    if request.GET.get("free"):
        events = events.filter(is_free=True)
    q = request.GET.get("q", "").strip()
    if q:
        events = events.filter(
            Q(name__icontains=q)
            | Q(short_description__icontains=q)
            | Q(description__icontains=q)
            | Q(city__name__icontains=q)
            | Q(location_text__icontains=q)
            | Q(venue_name__icontains=q)
        )

    page_obj = Paginator(events, 24).get_page(request.GET.get("page"))
    countries = (
        Country.objects.filter(
            Q(cities__events__approval_status=ApprovalStatus.APPROVED)
            | Q(events_unlinked__approval_status=ApprovalStatus.APPROVED)
        )
        .distinct()
        .order_by("name")
    )
    return render(
        request,
        "events/event_list.html",
        {
            "page_obj": page_obj,
            "categories": ActivityCategory.objects.filter(is_active=True),
            "countries": countries,
            "tags": tags,
            "when": when,
            "activity": activity,
            "filters": {
                "category": category or "",
                "tag": tag,
                "country": country or "",
                "free": bool(request.GET.get("free")),
                "q": q,
            },
            "breadcrumb_list": build_breadcrumbs([("Events", None)]),
        },
    )


def _next_date_link(event, user):
    """Shortcut to the activity's next occurrence, for its events' pages.

    Yearly activity: next year's event if it exists (visible to ``user``), else the
    pre-filled "Add <year> dates" form. Several-times-a-year activity: "Add another
    date" (a copy with the date left blank). None otherwise.
    """
    activity = event.related_activity
    if activity is None or not user.is_authenticated:
        return None
    if activity.recurrence == "seasonal":
        return {"another": True, "add_url": f"{reverse('events:event_add')}?copy={event.pk}&another=1"}
    if activity.recurrence != "yearly":
        return None
    year = event.start_date.year + 1
    existing = Event.objects.visible_to(user).filter(related_activity=activity, start_date__year=year).first()
    if existing:
        return {"year": year, "event": existing}
    return {"year": year, "add_url": f"{reverse('events:event_add')}?copy={event.pk}"}


def event_detail(request, slug):
    event = _visible_event_or_404(request, slug)
    return render(
        request,
        "events/event_detail.html",
        {
            "event": event,
            "performers": event.performers.all(),
            "can_edit": event.can_edit(request.user),
            "can_delete": event.can_delete(request.user),
            "next_year": _next_date_link(event, request.user),
            "city_choices": (
                City.objects.filter(country=event.country, approval_status=ApprovalStatus.APPROVED).order_by("name")
                if request.user.is_staff and event.needs_city_link and event.country_id
                else None
            ),
            "region_choices": (
                Region.objects.filter(country=event.country).order_by("name")
                if request.user.is_staff and event.needs_city_link and event.country_id
                else None
            ),
            "breadcrumb_list": build_breadcrumbs([("Events", "events:event_list"), (event.name, None)]),
            "seo": event_meta(event),
        },
    )


@login_required
def my_events(request):
    """Everything the user submitted, at any approval stage."""
    events = (
        Event.objects.filter(created_by=request.user)
        .select_related("category", "city__country", "country", *Event.PICTURE_RELATED)
        .order_by("-start_date")
    )
    return render(
        request,
        "events/my_events.html",
        {
            "events": events,
            "breadcrumb_list": build_breadcrumbs([("Events", "events:event_list"), ("My events", None)]),
        },
    )


def _next_year(day):
    """The same date a year later (Feb 29 -> Feb 28)."""
    if day is None:
        return None
    try:
        return day.replace(year=day.year + 1)
    except ValueError:
        return day.replace(year=day.year + 1, day=28)


def _next_year_name(name, year):
    """'Oktoberfest 2027' -> 'Oktoberfest 2028'; a name without the year gets it appended."""
    return name.replace(str(year), str(year + 1)) if str(year) in name else f"{name} {year + 1}"


def _copy_initial(source, another=False):
    """Form initial for another occurrence of ``source`` (same details): next year's
    (dates +1 year, year in the name bumped), or with ``another`` a further date of a
    several-times-a-year activity (dates left blank, name kept to edit)."""
    initial = {name: getattr(source, name) for name in EventForm._meta.fields}
    if another:
        initial.update(start_date=None, end_date=None)
    else:
        initial.update(
            name=_next_year_name(source.name, source.start_date.year),
            start_date=_next_year(source.start_date),
            end_date=_next_year(source.end_date),
        )
    return initial


@login_required
def event_add(request):
    initial, source = {}, None
    if request.GET.get("copy"):
        # "Add next year's dates" from an event: a recurring activity has one event per year.
        source = Event.objects.visible_to(request.user).filter(pk=request.GET["copy"]).first()
        if source:
            initial = _copy_initial(source, another=bool(request.GET.get("another")))
    elif request.GET.get("activity"):
        # "Add a date" from an activity page: pre-fill from the activity.
        activity = Activity.get_public_activities().filter(pk=request.GET["activity"]).first()
        if activity:
            initial = {
                "related_activity": activity,
                "name": activity.name,
                "category": activity.category,
                "short_description": activity.short_description,
                "description": activity.description,
                "city": activity.city,
                "country": None if activity.city_id else activity.country,
                "location_text": "" if activity.city_id else activity.suggested_location,
                "poi": activity.venue,
                "venue_name": activity.venue.name if activity.venue_id else "",
            }
    form = EventForm(request.POST or None, request.FILES or None, initial=initial)
    if source is not None and source.featured_media_id:
        form.fields["picture"].help_text += " Leave empty to keep the picture of the event you're copying."
    else:
        form.fields["picture"].help_text += " Leave empty to use the activity's picture, if it has one."
    if request.method == "POST" and form.is_valid():
        event = form.save(commit=False)
        event.created_by = request.user
        if request.user.is_staff:
            event.approval_status = ApprovalStatus.APPROVED
            event.save()
            messages.success(request, f"“{event.name}” is published.")
        else:
            event.save()
            event.submit_for_review(request.user)
            messages.success(
                request, f"Thanks! “{event.name}” was sent for review. Only you can see it until it's approved."
            )
        form.save_picture(request.user)
        if not form.cleaned_data.get("picture") and source is not None and source.featured_media_id:
            event.featured_media_id = source.featured_media_id  # next year's event keeps last year's picture
            event.save(update_fields=["featured_media"])
        return redirect("events:event_detail", slug=event.slug)
    return render(
        request,
        "events/event_form.html",
        {
            "form": form,
            "title": "Add an event",
            "breadcrumb_list": build_breadcrumbs([("Events", "events:event_list"), ("Add", None)]),
        },
    )


@login_required
def event_edit(request, slug):
    event = _visible_event_or_404(request, slug)
    if not event.can_edit(request.user):
        messages.error(request, "Approved events can only be changed by staff.")
        return redirect("events:event_detail", slug=slug)
    form = EventForm(request.POST or None, request.FILES or None, instance=event)
    if request.method == "POST" and form.is_valid():
        event = form.save()
        form.save_picture(request.user)
        # A creator's edit of a rejected / changes-requested event goes back to the queue.
        if not request.user.is_staff and event.approval_status in (
            ApprovalStatus.REJECTED,
            ApprovalStatus.CHANGES_REQUESTED,
            ApprovalStatus.DRAFT,
        ):
            event.submit_for_review(request.user)
            messages.success(request, "Saved and re-submitted for review.")
        else:
            messages.success(request, "Saved.")
        return redirect("events:event_detail", slug=event.slug)
    return render(
        request,
        "events/event_form.html",
        {
            "form": form,
            "event": event,
            "title": f"Edit: {event.name}",
            "breadcrumb_list": build_breadcrumbs(
                [
                    ("Events", "events:event_list"),
                    (event.name, ("events:event_detail", {"slug": event.slug})),
                    ("Edit", None),
                ]
            ),
        },
    )


@login_required
def event_delete(request, slug):
    event = _visible_event_or_404(request, slug)
    if not event.can_delete(request.user):
        messages.error(request, "Approved events can only be removed by staff.")
        return redirect("events:event_detail", slug=slug)
    if request.method == "POST":
        name = event.name
        try:
            event.delete()
        except ProtectedError as error:  # members' goals or reviews use it (S5)
            messages.error(request, in_use_message(name, error))
            return redirect("events:event_detail", slug=slug)
        messages.success(request, f"Deleted “{name}”.")
        return redirect("events:my_events")
    return render(request, "events/event_confirm_delete.html", {"event": event})


@staff_member_required
@require_POST
def event_link_city(request, slug):
    """Staff: attach a typed (unlisted) location to a catalogue city, either an
    existing city or a new one created here (approved, since staff create it)."""
    event = get_object_or_404(Event, slug=slug)
    if not event.needs_city_link:
        messages.info(request, "This event is already linked to a city.")
        return redirect("events:event_detail", slug=slug)
    if request.POST.get("city"):
        city = get_object_or_404(City, pk=request.POST["city"], approval_status=ApprovalStatus.APPROVED)
    else:
        name = (request.POST.get("name") or "").strip()
        try:
            lat = float(request.POST.get("latitude", ""))
            lng = float(request.POST.get("longitude", ""))
        except ValueError:
            lat = lng = None
        if not name or lat is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            messages.error(request, "To create the city, give its name and valid latitude/longitude.")
            return redirect("events:event_detail", slug=slug)
        regions = Region.objects.filter(country=event.country)
        region = regions.filter(pk=request.POST.get("region") or None).first()
        if region is None and regions.exists():
            messages.error(request, f"Choose the city's region in {event.country.name}.")
            return redirect("events:event_detail", slug=slug)
        same_name = City.objects.filter(country=event.country, name__iexact=name)
        existing = (
            (same_name.filter(region=region).first() or same_name.filter(region__isnull=True).first())
            if region
            else same_name.first()
        )
        if existing:
            city = existing
            if region and not city.region_id:
                city.region = region
                city.save(update_fields=["region"])
        else:
            now = timezone.now()
            city = City.objects.create(
                name=name,
                country=event.country,
                region=region,
                latitude=lat,
                longitude=lng,
                approval_status=ApprovalStatus.APPROVED,
                submitted_by=event.created_by or request.user,
                submitted_at=now,
                reviewed_by=request.user,
                reviewed_at=now,
            )
            messages.success(request, f"Created the city {city.name}, {city.country.name}.")
    event.city = city
    event.save()
    messages.success(request, f"Linked the event to {city.name}, {city.country.name}.")
    return redirect("events:event_detail", slug=slug)


# --- What's on (site roadmap R21) ---------------------------------------------------------------


def calendar_today(request):
    """/events/calendar/: the reader's current month, filters kept."""
    today = timezone.localdate()
    url = reverse("events:calendar", args=[today.year, today.month])
    return redirect(f"{url}?{request.GET.urlencode()}" if request.GET else url)


def calendar_month(request, year, month):
    """A month of events the reader may see: a grid on a laptop, a list of days on a phone."""
    from . import whats_on

    if not (1 <= month <= 12 and 1900 <= year <= 2200):
        raise Http404
    events = Event.objects.visible_to(request.user).select_related("category", "city__country", "country")
    category = request.GET.get("category", "")
    country = request.GET.get("country", "")
    if category:
        events = events.filter(category__slug=category)
    if country:
        events = events.filter(Q(city__country__slug=country) | Q(country__slug=country))
    found = whats_on.month_events(events, year, month)
    weeks = whats_on.month_grid(found, year, month)
    (prev_year, prev_month), (next_year, next_month) = whats_on.neighbours(year, month)
    first = date_cls(year, month, 1)
    return render(
        request,
        "events/event_calendar.html",
        {
            "weeks": weeks,
            "first": first,
            "today": timezone.localdate(),
            "busy_days": [day for week in weeks for day in week if day.in_month and day.events],
            "prev": (prev_year, prev_month),
            "next": (next_year, next_month),
            "event_count": len(found),
            "prev_first": date_cls(prev_year, prev_month, 1),
            "next_first": date_cls(next_year, next_month, 1),
            "categories": ActivityCategory.objects.filter(is_active=True),
            "countries": Country.objects.filter(approval_status=ApprovalStatus.APPROVED)
            .order_by("name")
            .only("name", "slug"),
            "filters": {"category": category, "country": country},
            "breadcrumb_list": build_breadcrumbs([("Events", "events:event_list"), (f"{first:%B %Y}", None)]),
        },
    )


def whats_on_fragment(request, kind, slug):
    """What's on and Things to do for a country / region / city / place page, loaded after that page
    (``partials/_whats_on.html``) because locations may not import events or activities."""
    from . import whats_on

    model = whats_on.TARGETS.get(kind)
    if model is None:
        raise Http404
    target = get_object_or_404(model, slug=slug, approval_status=ApprovalStatus.APPROVED)
    events = whats_on.events_for(kind, target, Event.objects.visible_to(request.user))
    activities = whats_on.things_to_do(kind, target)
    country = target if kind == "country" else (target.country if kind in ("city", "region") else target.city.country)
    return render(
        request,
        "events/_whats_on.html",
        {
            "kind": kind,
            "target": target,
            "events": events,
            "activities": activities,
            "nearby_km": whats_on.NEARBY_KM,
            "country_slug": country.slug if country else "",
        },
    )


def event_ics(request, slug):
    """ "Add to my calendar": the event as an .ics file, for anyone who may see it."""
    from django.http import HttpResponse

    from . import whats_on

    event = _visible_event_or_404(request, slug)
    url = request.build_absolute_uri(reverse("events:event_detail", args=[event.slug]))
    response = HttpResponse(whats_on.event_ics(event, url), content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{event.slug}.ics"'
    return response
