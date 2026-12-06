"""Messages for deletes refused by on_delete=PROTECT (standards-alignment S5).

Catalogue items (activities, events, cities, places) can't be deleted while members' bucket-list goals or reviews
use them. Views that delete catch ProtectedError and show what's in the way instead of a server error."""

from collections import Counter

from django.db.models import ProtectedError


def in_use_message(name: str, error: ProtectedError) -> str:
    """“Oktoberfest 2026” is used by 2 bucket list items and 1 review, so it can't be deleted."""
    counts = Counter()
    for obj in error.protected_objects:
        meta = obj._meta
        counts[(str(meta.verbose_name), str(meta.verbose_name_plural))] += 1
    parts = [f"{n} {plural if n != 1 else single}" for (single, plural), n in sorted(counts.items())]
    used_by = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"“{name}” is used by {used_by}, so it can't be deleted."
