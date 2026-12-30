"""The pages for a visitor's "Your list" (docs/plans/done/visitor-shortlist.md VS1). Members are sent to
their bucket list; everything about the list itself is in ``shortlist``."""

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_POST

from apps.core.ratelimit import limit
from apps.core.utils.breadcrumbs import build_breadcrumbs

from . import shortlist
from .models import BucketListItem

KIND_LABELS = {"activity": "Activity", "city": "City", "poi": "Place", "event": "Event"}


def _back(request):
    """The page the button was on, if it's one of ours."""
    target = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        return redirect(target)
    return redirect("bucketlists:shortlist")


def _wants_data(request):
    """The home page ticks items with ``fetch()``: it takes the list back instead of a page and a message."""
    return request.headers.get("X-Requested-With") == "fetch"


def your_list(request):
    if request.user.is_authenticated:
        return redirect("bucketlists:dashboard")
    rows = [
        {
            "kind": kind,
            "label": KIND_LABELS[kind],
            "item": target,
            "url": BucketListItem.url_for_target(kind, target),
        }
        for kind, target in shortlist.items(request)
    ]
    come_back = "?" + urlencode({"next": reverse("bucketlists:dashboard")})
    expires = shortlist.expires_at(request)
    return render(
        request,
        "bucketlists/shortlist.html",
        {
            "rows": rows,
            "max_items": shortlist.MAX_ITEMS,
            "expires": timezone.localdate(expires) if expires else None,
            "register_url": reverse("register") + come_back,
            "login_url": reverse("login") + come_back,
            "seo": {"noindex": True},
            "breadcrumb_list": build_breadcrumbs([("Your list", None)]),
        },
    )


@require_POST
@limit("shortlist", 100, 3600)
def add(request, kind, pk):
    if request.user.is_authenticated:
        return redirect("bucketlists:dashboard")
    try:
        target, is_new = shortlist.add(request, kind, pk)
    except shortlist.ListFull:
        if _wants_data(request):
            return JsonResponse({"message": shortlist.FULL_MESSAGE}, status=409)
        messages.warning(request, shortlist.FULL_MESSAGE)
    else:
        if _wants_data(request):
            return JsonResponse(shortlist.summary(request))
        if is_new:
            messages.success(request, f"Added “{target.name}” to your list.")
        else:
            messages.info(request, f"“{target.name}” is already on your list.")
    return _back(request)


@require_POST
@limit("shortlist", 100, 3600)
def remove(request, kind, pk):
    if request.user.is_authenticated:
        return redirect("bucketlists:dashboard")
    shortlist.remove(request, kind, pk)
    if _wants_data(request):
        return JsonResponse(shortlist.summary(request))
    return _back(request)
