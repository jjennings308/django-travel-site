from django import forms
from django.contrib import admin, messages

from apps.media_app.forms import MAX_PICTURE_MB, PictureFormMixin
from apps.trips.models import TripGrant, TripRole

from . import services
from .models import AgentProfile
from .states import US_STATES


class AgentProfileForm(PictureFormMixin, forms.ModelForm):
    # Declared here, not through setup_picture(): the admin builds its fieldsets from the class.
    picture = forms.ImageField(
        required=False, label="Photo", help_text=f"JPEG, PNG, WebP or iPhone HEIC, up to {MAX_PICTURE_MB} MB."
    )
    remove_picture = forms.BooleanField(required=False, label="Remove the current photo")
    states_served = forms.MultipleChoiceField(
        choices=US_STATES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=AgentProfile._meta.get_field("states_served").help_text,
    )


@admin.register(AgentProfile)
class AgentProfileAdmin(admin.ModelAdmin):
    form = AgentProfileForm
    list_display = ["vendor", "user", "is_active", "is_away", "back_on"]
    autocomplete_fields = ["vendor", "user", "pilot_members"]
    fieldsets = (
        (
            None,
            {
                "fields": ("vendor", "user", "is_active", "pilot_members"),
                "description": "Switching off with no pilot members left closes every open request and tells "
                "those members. To pause new requests, use Away.",
            },
        ),
        ("Shown on the page", {"fields": ("picture", "remove_picture", "specialties", "credentials")}),
        (
            "The arrangement",
            {"fields": ("states_served", "host_agency", "how_paid", "emergency_phone", "monthly_limit")},
        ),
        ("Away", {"fields": ("is_away", "back_on")}),
    )

    def save_model(self, request, obj, form, change):
        before = AgentProfile.objects.get(pk=obj.pk) if change else None
        obj._was_open = bool(before) and before.is_open
        if before and before.user_id != obj.user_id:  # the old login loses its trip access
            TripGrant.objects.filter(user_id=before.user_id, role=TripRole.AGENT).delete()
        super().save_model(request, obj, form, change)
        form.save_picture(request.user)

    def save_related(self, request, form, formsets, change):
        # After the pilot list is saved: switching off with nobody left on it means the agent has gone.
        super().save_related(request, form, formsets, change)
        agent = AgentProfile.objects.select_related("vendor", "user").get(pk=form.instance.pk)
        if form.instance._was_open and not agent.is_open:
            closed = services.agent_left(agent)
            if closed:
                messages.warning(request, f"Closed {closed} open request(s) and told those members.")
