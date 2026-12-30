from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from apps.core import seo
from apps.core.staff import is_staff_member, staff_only
from apps.core.utils.breadcrumbs import build_breadcrumbs

from . import services
from .forms import AgentMessageForm, AwayForm, MessageForm, RequestForm, StaffOpenForm, askable_trips
from .models import AgentProfile, HelpRequest

PAGE = ("Travel agent", "agent_desk:agent")


def _crumbs(*after):
    return build_breadcrumbs([(PAGE[0], reverse(PAGE[1])), *after])


def agent_page(request):
    """The agent's public page. 404 until offered to this person; staff may preview it before then."""
    user = request.user
    profile = services.offered_to(user)
    is_preview = False
    if profile is None and is_staff_member(user):
        profile = AgentProfile.objects.select_related("vendor", "featured_media").order_by("pk").first()
        is_preview = True
    if profile is None:
        raise Http404
    signed_in = user.is_authenticated
    is_agent = signed_in and profile.user_id == user.pk
    back_on = profile.back_on if profile.back_on and profile.back_on >= timezone.localdate() else None
    can_ask = signed_in and not is_preview and not is_agent
    return render(
        request,
        "agent_desk/agent.html",
        {
            "profile": profile,
            "vendor": profile.vendor,
            "is_preview": is_preview,
            "is_agent": is_agent,
            "back_on": back_on,
            "can_ask": can_ask,
            "paused": services.paused_message(profile) if can_ask else "",
            "has_requests": signed_in and user.help_requests.exists(),
            "register_url": reverse("register") + "?" + urlencode({"next": request.path}),
            "seo": seo.meta(
                title=f"Travel agent: {profile.vendor.name}",
                description=profile.vendor.short_description or profile.vendor.description,
                noindex=not profile.is_active,
            ),
            "breadcrumb_list": build_breadcrumbs([(PAGE[0], None)]),
        },
    )


@login_required
def ask(request):
    agent = services.offered_to(request.user)
    if agent is None or agent.user_id == request.user.pk:
        raise Http404
    paused = services.paused_message(agent)
    form = RequestForm(
        request.POST or None,
        member=request.user,
        agent=agent,
        initial={"trip": request.GET.get("trip"), "goals": request.GET.getlist("goal")},
    )
    if request.method == "POST" and not paused and form.is_valid():
        details = {name: form.cleaned_data[name] for name in RequestForm.Meta.fields}
        try:
            sent = services.open_request(request.user, agent, details, goals=form.cleaned_data["goals"])
        except services.Refused as refused:
            form.add_error(None, str(refused))
        else:
            messages.success(request, f"Sent. {agent.vendor.name} replies within 2 business days.")
            return redirect("agent_desk:request", pk=sent.pk)
    return render(
        request,
        "agent_desk/ask.html",
        {
            "agent": agent,
            "form": form,
            "paused": paused,
            "breadcrumb_list": _crumbs(("Ask for help", None)),
        },
    )


@login_required
def my_requests(request):
    requests = request.user.help_requests.select_related("agent__vendor", "trip")
    return render(
        request,
        "agent_desk/requests.html",
        {"requests": requests, "breadcrumb_list": _crumbs(("Your requests", None))},
    )


def _request_for(request, pk):
    """The request and this person's part in it; 404 when they have none."""
    found = get_object_or_404(
        HelpRequest.objects.select_related("agent__vendor", "agent__user", "member", "trip"), pk=pk
    )
    part = services.part_of(request.user, found)
    if part is None:
        raise Http404
    return found, part


@login_required
def conversation(request, pk):
    found, part = _request_for(request, pk)
    if part == services.STAFF:
        return _staff_conversation(request, found)
    form_class = AgentMessageForm if part == services.AGENT else MessageForm
    form = form_class()
    if request.method == "POST":
        form = form_class(request.POST, request.FILES)
        if form.is_valid():
            try:
                services.reply(request.user, found, **form.cleaned_data)
            except services.Refused as refused:
                form.add_error(None, str(refused))
            else:
                messages.success(request, "Message sent.")
                return redirect("agent_desk:request", pk=pk)
    return _show(request, found, part, form)


def _staff_conversation(request, found):
    """Staff read a conversation only after saying why; the reason is kept."""
    if request.method == "GET" and services.staff_has_opened(request.user, found):
        return _show(request, found, services.STAFF, None)
    if request.method == "POST" and "reason" not in request.POST:  # staff read; they never write
        raise PermissionDenied
    form = StaffOpenForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        services.record_staff_view(request.user, found, form.cleaned_data["reason"])
        return redirect("agent_desk:request", pk=found.pk)
    return render(
        request,
        "agent_desk/staff_open.html",
        {"help_request": found, "form": form, "breadcrumb_list": _crumbs((f"Request #{found.pk}", None))},
    )


def _show(request, found, part, form):
    access = services.trip_access(found)
    may_let_in = (
        part == services.MEMBER and found.is_open and found.trip and found.trip.created_by_id == request.user.pk
    )
    link_trips = None
    if part == services.MEMBER and found.is_open and not found.trip_id:
        link_trips = askable_trips(request.user)
    list_page = {services.MEMBER: ("Your requests", "agent_desk:requests"), services.AGENT: ("Desk", "agent_desk:desk")}
    label, name = list_page.get(part, ("Overview", "agent_desk:overview"))
    return render(
        request,
        "agent_desk/request.html",
        {
            "help_request": found,
            "part": part,
            "form": form,
            "thread": found.messages.select_related("author"),
            "goals": found.goals.all(),
            "link_trips": link_trips,
            "may_let_in": may_let_in,
            "agent_let_in": access == "agent",
            "agent_already_on_trip": access not in (None, "agent"),
            "breadcrumb_list": _crumbs((label, reverse(name)), (f"Request #{found.pk}", None)),
        },
    )


@login_required
@require_POST
def change_stage(request, pk):
    found, part = _request_for(request, pk)
    action = request.POST.get("action")
    if part != (services.MEMBER if action == "withdraw" else services.AGENT):
        raise PermissionDenied
    try:
        if action == "withdraw":
            services.withdraw(request.user, found)
        elif action == "working":
            services.mark_working(request.user, found)
        elif action == "booked":
            services.mark_booked(request.user, found, request.POST.get("kind"))
        elif action == "close":
            services.close(request.user, found, request.POST.get("reason"))
        else:
            raise services.Refused("Choose what to do.")
    except services.Refused as refused:
        messages.error(request, str(refused))
    return redirect("agent_desk:request", pk=pk)


@login_required
@require_POST
def link_trip(request, pk):
    found, part = _request_for(request, pk)
    if part != services.MEMBER:
        raise PermissionDenied
    chosen = request.POST.get("trip", "")
    trip = askable_trips(request.user).filter(pk=chosen).first() if chosen.isdigit() else None
    try:
        if trip is None:
            raise services.Refused("Choose one of your trips.")
        services.connect_trip(request.user, found, trip)
    except services.Refused as refused:
        messages.error(request, str(refused))
    return redirect("agent_desk:request", pk=pk)


@login_required
def trip_access(request, pk):
    """The grant screen (says what the agent will see), and taking that access away again."""
    found, part = _request_for(request, pk)
    if part != services.MEMBER or not found.trip or found.trip.created_by_id != request.user.pk:
        raise PermissionDenied
    if request.method == "POST":
        try:
            if request.POST.get("action") == "remove":
                services.remove_access(request.user, found)
                messages.success(request, f"{found.agent.vendor.name} can no longer open the trip.")
            else:
                services.let_in(request.user, found)
                messages.success(request, f"{found.agent.vendor.name} can now open the trip.")
        except services.Refused as refused:
            messages.error(request, str(refused))
        return redirect("agent_desk:request", pk=pk)
    return render(
        request,
        "agent_desk/let_in.html",
        {
            "help_request": found,
            "breadcrumb_list": _crumbs(
                (f"Request #{pk}", reverse("agent_desk:request", args=[pk])), ("Trip access", None)
            ),
        },
    )


@login_required
def attachment(request, pk, message_pk):
    found, part = _request_for(request, pk)
    if part == services.STAFF and not services.staff_has_opened(request.user, found):
        raise Http404
    message = get_object_or_404(found.messages.exclude(attachment=""), pk=message_pk)
    try:
        handle = message.attachment.open("rb")
    except FileNotFoundError:  # dev has no private_uploads: not a 500
        raise Http404("That file isn't available.") from None
    response = FileResponse(
        handle, as_attachment=False, filename=f"quote-{message.pk}.pdf", content_type="application/pdf"
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    response["Content-Security-Policy"] = "sandbox"
    return response


@login_required
def desk(request):
    """The agent's own list, and their away switch."""
    agent = services.desk_of(request.user)
    if agent is None:
        raise Http404
    form = AwayForm(request.POST or None, initial={"is_away": agent.is_away, "back_on": agent.back_on})
    if request.method == "POST" and form.is_valid():
        services.set_away(request.user, form.cleaned_data["is_away"], form.cleaned_data["back_on"])
        messages.success(request, "Saved.")
        return redirect("agent_desk:desk")
    requests = list(agent.requests.select_related("member", "trip"))
    for found in requests:
        found.is_late = services.is_overdue(found)
    return render(
        request,
        "agent_desk/desk.html",
        {
            "form": form,
            "open_requests": [r for r in requests if r.is_open],
            "closed_requests": [r for r in requests if not r.is_open],
            "breadcrumb_list": _crumbs(("Desk", None)),
        },
    )


@staff_only
def overview(request):
    """Stages and response times; no message text."""
    requests = list(HelpRequest.objects.select_related("member", "agent__vendor"))
    for found in requests:
        found.is_late = services.is_overdue(found)
    return render(
        request,
        "agent_desk/overview.html",
        {"requests": requests, "breadcrumb_list": _crumbs(("Overview", None))},
    )
