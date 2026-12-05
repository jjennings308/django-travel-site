"""Page templates carry no colours and no browser dialogs (standards-alignment S4; AGENTS.md "Templates and design
system" and "Alpine.js and front-end behaviour").

Colour lives in styles.css (tokens and the shared sbl-* components), never in a template's style attribute or
<style> block. Emails and the PDF booklet are allowed exceptions. Destructive actions are confirmed inline with
partials/_confirm_button.html, never with confirm() / alert()."""

import re
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase

BASE = Path(settings.BASE_DIR)
COLOUR = re.compile(
    r"(?<![\w-])color\s*:|background(?:-color)?\s*:\s*(?!url\()|border(?:-[a-z]+)*-color\s*:|rgba?\(|#[0-9a-fA-F]{3,8}\b"
    r"|var\(--color-",
)
STYLE_ATTR = re.compile(r'\bstyle="([^"]*)"')
STYLE_BLOCK = re.compile(r"<style\b[^>]*>(.*?)</style>", re.S)
DIALOG = re.compile(r"\b(?:confirm|alert)\(")

# Templates allowed to carry a colour, each with its reason. Keep this short.
ALLOWED = {
    # A member's own category colour, picked by them: data, not design (a deviation in AGENTS.project.md).
    "apps/bucketlists/templates/bucketlists/categories.html": "member-chosen category colour",
    "apps/bucketlists/templates/bucketlists/partials/_item_card.html": "member-chosen category colour",
    # Each approval queue's colour, set by staff in the admin (ApprovalQueue.color, a hex value).
    "apps/approval_system/templates/approval_system/dashboard.html": "staff-chosen approval queue colour",
}


def page_templates():
    for path in sorted([*BASE.glob("apps/*/templates/**/*.html"), *BASE.glob("templates/**/*.html")]):
        rel = path.relative_to(BASE).as_posix()
        if "/emails/" in rel or "/email/" in rel or "/pdf/" in rel:
            continue  # emails and the PDF booklet may style inline
        yield rel, path.read_text(encoding="utf-8")


class NoColoursInTemplatesTests(SimpleTestCase):
    def test_no_inline_colours(self):
        found = []
        for rel, text in page_templates():
            if rel in ALLOWED:
                continue
            chunks = STYLE_ATTR.findall(text) + STYLE_BLOCK.findall(text)
            found += [f"{rel}: {chunk.strip()[:80]}" for chunk in chunks if COLOUR.search(chunk)]
        self.assertEqual(found, [], "move these colours into styles.css (a token class or a shared component)")

    def test_allowed_list_is_still_needed(self):
        for rel in ALLOWED:
            text = (BASE / rel).read_text(encoding="utf-8")
            chunks = STYLE_ATTR.findall(text) + STYLE_BLOCK.findall(text)
            self.assertTrue(any(COLOUR.search(chunk) for chunk in chunks), f"{rel} has no colour left: drop it")


class NoBrowserDialogsTests(SimpleTestCase):
    def test_no_confirm_or_alert(self):
        found = [rel for rel, text in page_templates() if DIALOG.search(text)]
        self.assertEqual(found, [], "confirm inline with partials/_confirm_button.html")

    def test_confirm_button_submits_without_javascript(self):
        html = render_to_string(
            "partials/_confirm_button.html",
            {
                "label": "Delete album",
                "question": "Delete this album?",
                "class": "sbl-btn",
                "name": "delete",
                "value": "1",
            },
        )
        self.assertIn('type="submit" name="delete" value="1"', html)
        self.assertIn("Delete this album?", html)
        self.assertIn("x-cloak", html)  # the question and No stay hidden until the first click
