import time

from django.conf import settings

from . import seo

# Pages whose address holds a secret (shared trip links, invites, password reset, email verification,
# unsubscribe): never sent to the visit statistics.
ANALYTICS_SKIP = (
    "/public/",
    "/trips/invite/",
    "/accounts/reset/",
    "/accounts/verify-email/",
    "/accounts/email/confirm/",
    "/notifications/unsubscribe/",
)


def site_branding(request):
    """Existing function - provides site branding information"""
    return {
        "SITE_NAME": getattr(settings, "SITE_NAME", ""),
        "SITE_TAGLINE": getattr(settings, "SITE_TAGLINE", ""),
        "IS_STAGING": getattr(settings, "STAGING", False),  # the staging bar (R16)
        # Link previews and search engines (R22, partials/_seo.html): the page's address on SITE_URL,
        # without the query string, and the share picture used when a page has none of its own.
        "CANONICAL_URL": seo.absolute(request.path),
        "DEFAULT_SHARE_IMAGE": seo.default_image(),
        # In DEBUG, a changing ?v= on the stylesheet so the browser never shows
        # stale CSS while styles are being edited; empty in production.
        "TAILWIND_CSS_VERSION": int(time.time()) if settings.DEBUG else "",
        # Map provider settings for templates/partials/_map.html (no key is ever exposed for "osm").
        "MAP_PROVIDER": getattr(settings, "MAP_PROVIDER", "osm"),
        "MAP_TILE_URL": getattr(settings, "MAP_TILE_URL", ""),
        "MAP_ATTRIBUTION": getattr(settings, "MAP_ATTRIBUTION", ""),
        # Visit statistics (partials/_analytics.html): only where configured, never on a secret address.
        "ANALYTICS_SCRIPT_URL": "" if request.path.startswith(ANALYTICS_SKIP) else settings.ANALYTICS_SCRIPT_URL,
        "ANALYTICS_WEBSITE_ID": settings.ANALYTICS_WEBSITE_ID,
    }


def user_settings(request):
    """
    Make user's AccountSettings available in all templates

    Provides:
        - user_units: 'metric' or 'imperial'
        - user_currency: 'USD', 'EUR', etc.
        - user_language: 'en', 'es', etc.
        - user_timezone: 'America/New_York', etc.
        - user_theme: 'brand', 'light', 'dark'
        - user_settings: Full AccountSettings object

    Usage in templates (after adding to TEMPLATES context_processors):
        {{ poi.elevation|elevation:user_units }}
    """
    defaults = {
        "user_units": "metric",
        "user_currency": "USD",
        "user_language": "en",
        "user_timezone": "UTC",
        "user_theme": "brand",
    }

    if request.user.is_authenticated:
        try:
            user_settings_obj = request.user.settings
            return {
                "user_units": user_settings_obj.units,
                "user_currency": user_settings_obj.preferred_currency,
                "user_language": user_settings_obj.language,
                "user_timezone": user_settings_obj.timezone,
                "user_theme": user_settings_obj.theme,
                "user_settings": user_settings_obj,  # Full settings object
            }
        except Exception:
            # Settings don't exist or error occurred
            # Return defaults instead
            pass

    return defaults
