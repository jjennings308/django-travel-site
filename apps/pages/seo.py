"""Who made and owns the site, as schema.org JSON-LD on the public home page (James, 2026-12-12): TAZ Computer built
it (``creator``); TAZ Holdings owns both (``parentOrganization``). No ``sameAs``: that means "the same thing", and
neither company is ShareBucketList."""

from django.conf import settings
from django.templatetags.static import static

from apps.core.seo import absolute

BUILDER_NAME = "TAZ Computer"
BUILDER_URL = "https://tazcomputer.com"
# The id tazcomputer.com's own JSON-LD uses, so the two sites describe one entity.
BUILDER_ID = f"{BUILDER_URL}/#business"
OWNER_NAME = "TAZ Holdings"


def site_jsonld():
    home = settings.SITE_URL.rstrip("/") + "/"
    organization = f"{home}#organization"
    return {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "@id": organization,
                "name": settings.SITE_NAME,
                "url": home,
                "logo": absolute(static("core/branding/png/sbl-logo-hero-2400x1200.png")),
                "parentOrganization": {"@type": "Organization", "name": OWNER_NAME},
            },
            {
                "@type": "WebSite",
                "@id": f"{home}#website",
                "name": settings.SITE_NAME,
                "url": home,
                "publisher": {"@id": organization},
                "creator": {"@type": "Organization", "@id": BUILDER_ID, "name": BUILDER_NAME, "url": BUILDER_URL},
            },
        ],
    }
