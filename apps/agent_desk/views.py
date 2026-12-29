from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode

from apps.core import seo
from apps.core.staff import is_staff_member
from apps.core.utils.breadcrumbs import build_breadcrumbs

from .models import AgentProfile


def agent_page(request):
    """The agent's public page. 404 until switched on; staff may preview it before then."""
    profile = AgentProfile.objects.shown()
    is_preview = False
    if profile is None and is_staff_member(request.user):
        profile = AgentProfile.objects.select_related("vendor", "featured_media").order_by("pk").first()
        is_preview = True
    if profile is None:
        raise Http404
    back_on = profile.back_on if profile.back_on and profile.back_on >= timezone.localdate() else None
    return render(
        request,
        "agent_desk/agent.html",
        {
            "profile": profile,
            "vendor": profile.vendor,
            "is_preview": is_preview,
            "back_on": back_on,
            "register_url": reverse("register") + "?" + urlencode({"next": request.path}),
            "seo": seo.meta(
                title=f"Travel agent: {profile.vendor.name}",
                description=profile.vendor.short_description or profile.vendor.description,
                noindex=is_preview,
            ),
            "breadcrumb_list": build_breadcrumbs([("Travel agent", None)]),
        },
    )
