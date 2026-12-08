"""A short "Firefox on Windows" from a browser's user-agent string, for the login history (decided by James
2026-12-07). Plain substring checks, no parser dependency; good enough to recognise your own devices."""

# Order matters: Edge and Opera say "Chrome", Chrome says "Safari", iPads and iPhones say "Mac OS X".
BROWSERS = (
    ("Edg/", "Edge"),
    ("OPR/", "Opera"),
    ("SamsungBrowser/", "Samsung Internet"),
    ("Firefox/", "Firefox"),
    ("FxiOS/", "Firefox"),
    ("CriOS/", "Chrome"),
    ("Chrome/", "Chrome"),
    ("Safari/", "Safari"),
)
SYSTEMS = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("Mac OS X", "Mac"),
    ("Macintosh", "Mac"),
    ("CrOS", "ChromeOS"),
    ("Linux", "Linux"),
)


def describe(user_agent):
    """ "Chrome on Windows", "Safari on iPhone", "Firefox", "Unknown browser"."""
    text = user_agent or ""
    browser = next((name for marker, name in BROWSERS if marker in text), "")
    system = next((name for marker, name in SYSTEMS if marker in text), "")
    if browser and system:
        return f"{browser} on {system}"
    return browser or (f"A browser on {system}" if system else "Unknown browser")
