from datetime import datetime
from zoneinfo import ZoneInfo, available_timezones

from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.models import Group
from django.db.models import Exists, OuterRef

# AccountSettingsForm supplies the ISO 4217 currency choices
from .forms import AccountSettingsForm
from .models import (
    AccountSettings,
    ContentProviderProfile,
    LoginEvent,
    Profile,
    RoleRequest,
    SignupCode,
    TravelPreferences,
    User,
    UserRole,
    VendorProfile,
)

COMMON_TIMEZONES = [
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "Europe/London",
    "Europe/Rome",
    "Europe/Paris",
    "Europe/Berlin",
    "Asia/Tokyo",
    "Asia/Shanghai",
    "Asia/Hong_Kong",
    "Australia/Sydney",
]


def timezone_choices_grouped():
    all_tzs = sorted(available_timezones())
    common = [(tz, tz) for tz in COMMON_TIMEZONES if tz in all_tzs]
    remaining = [(tz, tz) for tz in all_tzs if tz not in COMMON_TIMEZONES]
    return [
        ("Common Timezones", common),
        ("All Timezones", remaining),
    ]


# Inherits AccountSettingsForm for its currency choices
class AccountSettingsAdminForm(AccountSettingsForm):
    """
    Admin form for AccountSettings that includes:
    - ISO 4217 currency choices from AccountSettingsForm
    - Timezone dropdown with preview
    """

    timezone = forms.ChoiceField(choices=[], required=True)

    class Meta:
        model = AccountSettings
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Currency choices come from AccountSettingsForm.preferred_currency

        # Set up timezone choices
        self.fields["timezone"].choices = timezone_choices_grouped()

        tz = self.initial.get("timezone") or getattr(self.instance, "timezone", "UTC") or "UTC"
        try:
            now_local = datetime.now(ZoneInfo(tz)).strftime("%a %b %d, %Y %I:%M %p")
            self.fields[
                "timezone"
            ].help_text = f"IANA timezone (e.g. America/New_York). Current local time: {now_local}"
        except Exception:
            self.fields["timezone"].help_text = "IANA timezone (e.g. America/New_York)."


# ----------------------------
# Inline Models
# ----------------------------


class ProfileInline(admin.StackedInline):
    model = Profile
    can_delete = False
    extra = 0
    fk_name = "user"


class TravelPreferencesInline(admin.StackedInline):
    model = TravelPreferences
    can_delete = False
    extra = 0
    fk_name = "user"
    fields = (
        "budget_preference",
        "travel_styles",
        "travel_pace",
        "fitness_level",
        "mobility_restrictions",
    )


class AccountSettingsInline(admin.StackedInline):
    model = AccountSettings
    can_delete = False
    extra = 0
    fk_name = "user"
    form = AccountSettingsAdminForm
    fields = (
        "timezone",
        "language",
        "units",
        "preferred_currency",
        "theme",
        "email_notifications",
        "push_notifications",
    )


# ----------------------------
# Custom User Admin
# ----------------------------


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    model = User
    inlines = (ProfileInline, TravelPreferencesInline, AccountSettingsInline)

    class Media:
        js = ("accounts/js/timezone_preview.js",)

    ordering = ("username",)
    list_display = (
        "username",
        "email",
        "first_name",
        "last_name",
        "subscription_tier",
        "is_verified",
        "is_vendor",
        "is_content_provider",
        "is_staff",
        "is_active",
        "created_at",
    )

    list_filter = (
        "is_staff",
        "is_superuser",
        "is_active",
        "is_verified",
        "subscription_tier",
        "groups",
    )

    search_fields = ("username", "email", "first_name", "last_name")
    readonly_fields = ("created_at", "updated_at", "last_login", "date_joined")

    actions = ["suspend_accounts", "unsuspend_accounts"]

    @admin.action(description="Suspend selected accounts (sign them out and block sign-in)")
    def suspend_accounts(self, request, queryset):
        """Site roadmap R15. Type a reason in Suspension reason first if you want one recorded."""
        from django.utils import timezone

        changed = 0
        for user in queryset.exclude(pk=request.user.pk).filter(is_superuser=False):
            user.is_active = False
            user.suspended_at = timezone.now()
            user.suspension_reason = user.suspension_reason or f"Suspended by {request.user.username}"
            user.save(update_fields=["is_active", "suspended_at", "suspension_reason"])
            changed += 1
        self.message_user(request, f"Suspended {changed} account(s). They are signed out on their next request.")

    @admin.action(description="Unsuspend selected accounts")
    def unsuspend_accounts(self, request, queryset):
        changed = queryset.exclude(suspended_at=None).update(is_active=True, suspended_at=None, suspension_reason="")
        self.message_user(request, f"Unsuspended {changed} account(s).")

    fieldsets = (
        (None, {"fields": ("username", "email", "password")}),
        (
            "Personal info",
            {
                "fields": (
                    "first_name",
                    "last_name",
                    "date_of_birth",
                    "phone_number",
                )
            },
        ),
        (
            "Permissions",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                )
            },
        ),
        (
            "Account Status",
            {
                "fields": (
                    "is_verified",
                    "subscription_tier",
                    "subscription_expires",
                    "profile_visibility",
                    "trip_creation_blocked",
                    "deletion_requested_at",
                    "suspended_at",
                    "suspension_reason",
                )
            },
        ),
        (
            "Important dates",
            {
                "fields": (
                    "last_login",
                    "date_joined",
                    "created_at",
                    "updated_at",
                )
            },
        ),
    )

    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "username",
                    "email",
                    "first_name",
                    "last_name",
                    "password1",
                    "password2",
                    "is_staff",
                    "is_superuser",
                ),
            },
        ),
    )

    def get_queryset(self, request):
        # The list page shows both role columns; annotate them so each row doesn't run two group queries.
        def in_group(name):
            return Exists(Group.objects.filter(user=OuterRef("pk"), name=name))

        return (
            super()
            .get_queryset(request)
            .annotate(_is_vendor=in_group("Vendors"), _is_content_provider=in_group("Content Providers"))
        )

    def is_vendor(self, obj):
        """Show if user has vendor role"""
        return obj._is_vendor

    is_vendor.boolean = True
    is_vendor.short_description = "Vendor"

    def is_content_provider(self, obj):
        """Show if user has content provider role"""
        return obj._is_content_provider

    is_content_provider.boolean = True
    is_content_provider.short_description = "Content Provider"


# ----------------------------
# Profile Admin
# ----------------------------


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "home_city",
        "home_country",
        "countries_visited_count",
        "trips_completed_count",
        "created_at",
    )

    search_fields = (
        "user__username",
        "user__email",
        "user__first_name",
        "user__last_name",
        "home_city",
        "home_country",
    )

    readonly_fields = ("created_at", "updated_at")


# ----------------------------
# Travel Preferences Admin
# ----------------------------


@admin.register(TravelPreferences)
class TravelPreferencesAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "budget_preference",
        "travel_pace",
        "fitness_level",
    )

    list_filter = (
        "budget_preference",
        "travel_pace",
        "fitness_level",
        "mobility_restrictions",
    )

    search_fields = (
        "user__username",
        "user__email",
        "user__first_name",
        "user__last_name",
    )

    readonly_fields = ("created_at", "updated_at")


# ----------------------------
# Account Settings Admin
# ----------------------------


@admin.register(AccountSettings)
class AccountSettingsAdmin(admin.ModelAdmin):
    form = AccountSettingsAdminForm

    class Media:
        js = ("accounts/js/timezone_preview.js",)

    list_display = (
        "user",
        "timezone",
        "language",
        "units",
        "theme",
    )

    list_filter = (
        "language",
        "units",
        "theme",
        "email_notifications",
        "marketing_emails",
    )

    search_fields = (
        "user__username",
        "user__email",
        "user__first_name",
        "user__last_name",
    )

    readonly_fields = ("created_at", "updated_at")


# ----------------------------
# Role Request Admin
# ----------------------------


@admin.register(RoleRequest)
class RoleRequestAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "requested_role",
        "status",
        "created_at",
        "reviewed_at",
        "reviewed_by",
    )

    list_filter = (
        "status",
        "requested_role",
        "created_at",
    )

    search_fields = (
        "user__username",
        "user__email",
        "business_name",
    )

    readonly_fields = (
        "created_at",
        "updated_at",
        "reviewed_at",
        "document_download",
    )

    @admin.display(description="Supporting documents")
    def document_download(self, obj):
        """The file is in private storage (no public URL); link to the access-checked view."""
        from django.urls import reverse
        from django.utils.html import format_html

        if not obj.pk or not obj.supporting_documents:
            return "—"
        return format_html('<a href="{}">Download</a>', reverse("role_request_document", args=[obj.pk]))

    fieldsets = (
        (
            "Request Information",
            {
                "fields": (
                    "user",
                    "requested_role",
                    "status",
                    "created_at",
                )
            },
        ),
        (
            "Application Details",
            {
                "fields": (
                    "business_name",
                    "business_description",
                    "website",
                    "business_license",
                    "document_download",
                )
            },
        ),
        (
            "Review",
            {
                "fields": (
                    "reviewed_by",
                    "reviewed_at",
                    "review_notes",
                    "rejection_reason",
                )
            },
        ),
    )

    def save_model(self, request, obj, form, change):
        """Auto-handle status changes from admin"""
        if change:  # If editing existing
            old_status = RoleRequest.objects.get(pk=obj.pk).status
            new_status = obj.status

            # If manually approved in admin
            if old_status == "pending" and new_status == "approved":
                obj.approve(reviewed_by=request.user)
                return  # approve() calls save()

            # If manually rejected in admin
            elif old_status == "pending" and new_status == "rejected":
                if not obj.rejection_reason:
                    obj.rejection_reason = "Manually rejected by admin"
                obj.reject(reviewed_by=request.user, reason=obj.rejection_reason)
                return  # reject() calls save()

        super().save_model(request, obj, form, change)


# ----------------------------
# Vendor Profile Admin
# ----------------------------


@admin.register(VendorProfile)
class VendorProfileAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "business_name",
        "verification_status",
        "total_listings",
        "average_rating",
        "total_bookings",
    )

    list_filter = ("verification_status",)

    search_fields = (
        "user__username",
        "user__email",
        "business_name",
    )

    readonly_fields = ("created_at", "updated_at")


# ----------------------------
# Content Provider Profile Admin
# ----------------------------


@admin.register(ContentProviderProfile)
class ContentProviderProfileAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "total_contributions",
        "content_rating",
    )

    search_fields = (
        "user__username",
        "user__email",
    )

    readonly_fields = ("created_at", "updated_at")


# ============================================================================
# App-wide trip roles
# ============================================================================


@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    """An app-wide trip capability, assigned to a person rather than a trip.

    Editing normally happens inline on the user; the user admin with the role
    and trip-grant inlines is registered from ``trips.admin`` so this app does
    not import ``trips``.
    """

    list_display = ("user", "role", "granted_by", "granted_at")
    list_filter = ("role",)
    search_fields = ("user__username", "user__email")
    autocomplete_fields = ("user", "granted_by")


class UserRoleInline(admin.TabularInline):
    """Roles editable from the user, so a person's standing is one page.

    ``fk_name`` is required because ``UserRole`` points at the user model twice.
    """

    model = UserRole
    fk_name = "user"
    extra = 1
    autocomplete_fields = ("granted_by",)
    verbose_name = "app role"
    verbose_name_plural = "app roles"


@admin.register(SignupCode)
class SignupCodeAdmin(admin.ModelAdmin):
    """Codes that let someone register while sign-up is invite-only (site roadmap R14). Leave
    Code as suggested (8 letters, no look-alikes) or type your own; hand it out as a link:
    https://sharebucketlist.com/accounts/register/?code=CODE"""

    list_display = ("code", "note", "uses_left", "expires_at", "created_by", "created_at")
    search_fields = ("code", "note")
    readonly_fields = ("created_by", "created_at")

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(LoginEvent)
class LoginEventAdmin(admin.ModelAdmin):
    """Sign-ins and failed attempts (login history, decided by James 2026-12-07). Read-only, superusers only; members
    see their own in Settings and staff see an account's on its staff page."""

    list_display = ("at", "user", "succeeded", "reason", "ip", "device")
    list_filter = ("succeeded", "reason")
    search_fields = ("user__username", "user__email", "ip")
    date_hierarchy = "at"
    list_select_related = ("user",)
    readonly_fields = ("user", "at", "succeeded", "reason", "ip", "user_agent")

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser
