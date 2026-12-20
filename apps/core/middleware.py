from django.utils import timezone

try:
    from zoneinfo import ZoneInfo  # Python 3.9+
except ImportError:
    ZoneInfo = None


class UserTimezoneMiddleware:
    """
    Activates the authenticated user's timezone (if available).
    Works for both public site and Django admin.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        tzname = "UTC"

        if request.user.is_authenticated:
            # The zone chosen in Settings (AccountSettings). Until R21 this read the deprecated
            # UserPreferences, which nobody has, so everyone was UTC. UserThemeMiddleware reads the
            # same related object, so the two share one query.
            settings_row = getattr(request.user, "settings", None)
            tzname = getattr(settings_row, "timezone", None) or "UTC"

        if ZoneInfo:
            try:
                timezone.activate(ZoneInfo(tzname))
            except Exception:
                timezone.deactivate()
        else:
            # Fallback: if ZoneInfo isn't available for some reason
            timezone.deactivate()

        return self.get_response(request)


THEMES = ("brand", "light", "dark")
THEME_COOKIE_AGE = 60 * 60 * 24 * 365


class UserThemeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        theme = "brand"

        user_theme = None
        if request.user.is_authenticated:
            s = getattr(request.user, "settings", None)
            user_theme = getattr(s, "theme", None) if s else None

        # Prefer DB theme if valid
        if user_theme in THEMES:
            theme = user_theme
        else:
            # Only fall back to cookie for anonymous / missing prefs
            cookie_theme = request.COOKIES.get("ui_theme")
            if cookie_theme in THEMES:
                theme = cookie_theme

        request.theme = theme
        response = self.get_response(request)

        # keep cookie synced with resolved theme
        # Server-read only (no JS uses it): HttpOnly; Secure whenever the request came over HTTPS.
        response.set_cookie(
            "ui_theme", theme, max_age=THEME_COOKIE_AGE, secure=request.is_secure(), httponly=True, samesite="Lax"
        )

        return response


class CurrentUserMiddleware:
    """Make ``request.user`` available to code without a request (``apps.core.current``)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from .current import acting_as

        with acting_as(getattr(request, "user", None)):
            return self.get_response(request)


class NoIndexMiddleware:
    """Staging only: tell search engines not to index anything (site roadmap R16)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response
