from django import forms
from django.contrib import admin

from apps.media_app.forms import MAX_PICTURE_MB, PictureFormMixin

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
    autocomplete_fields = ["vendor", "user"]
    fieldsets = (
        (None, {"fields": ("vendor", "user", "is_active")}),
        ("Shown on the page", {"fields": ("picture", "remove_picture", "specialties", "credentials")}),
        (
            "The arrangement",
            {"fields": ("states_served", "host_agency", "how_paid", "emergency_phone", "monthly_limit")},
        ),
        ("Away", {"fields": ("is_away", "back_on")}),
    )

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        form.save_picture(request.user)
