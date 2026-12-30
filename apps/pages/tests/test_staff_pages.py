"""Every staff page (standards S8, decided by James 2026-12-06): one gate, the Staff group (``apps.core.staff``),
and a help link to its section of "Running the site".

A new view wrapped in ``staff_only`` fails ``test_every_staff_view_is_listed`` until it is added to STAFF_PAGES
(with its help link) or to NOT_PAGES (with the reason it has none).
"""

import csv
import importlib
import io

from django.apps import apps as django_apps
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase
from django.urls import URLPattern, URLResolver, get_resolver, reverse

from apps.accounts.models import RoleRequest
from apps.approval_system.models import ApprovalQueue, ApprovalStatus
from apps.core.staff import STAFF_GROUP
from apps.core.testing import make_staff
from apps.locations.models import City, Country
from apps.pages import helpdocs
from apps.pages.tests.test_help import link_ok

User = get_user_model()
GUIDE = "/help/running-the-site/"

# Staff views that aren't pages, so carry no help link.
NOT_PAGES = {
    "staff:admin_toggle_user_status": "POST from the account page",
    "admin_tools:import_cancel": "POST from the preview page",
    "admin_tools:import_template": "CSV download",
    "admin_tools:export": "CSV download",
    "approval_system:bulk_action": "POST from a queue",
    "approval_system:api_pending_counts": "JSON",
    "approval_system:api_review_stats": "JSON",
    "events:event_link_city": "POST from the event page",
}


def staff_views():
    """URL name -> view for every pattern whose view is wrapped in ``staff_only``."""
    found = {}

    def walk(resolver, namespace):
        for pattern in resolver.url_patterns:
            if isinstance(pattern, URLResolver):
                inner = f"{namespace}:{pattern.namespace}" if namespace and pattern.namespace else pattern.namespace
                walk(pattern, inner or namespace)
            elif isinstance(pattern, URLPattern) and getattr(pattern.callback, "is_staff_page", False):
                found[f"{namespace}:{pattern.name}" if namespace else pattern.name] = pattern.callback

    walk(get_resolver(), "")
    return found


class StaffPageTests(TestCase):
    def setUp(self):
        self.staff = make_staff(User.objects.create_user("staffer", "s@example.com", "pw-1234-abcd"))
        self.member = User.objects.create_user("alice", "a@example.com", "pw-1234-abcd")
        country = Country.objects.create(name="Testland", slug="testland", iso_code="TL", iso3_code="TLD")
        self.city = City.objects.create(
            name="Testville",
            slug="testville",
            country=country,
            latitude=1,
            longitude=2,
            approval_status=ApprovalStatus.PENDING,
            submitted_by=self.member,
        )
        queue = ApprovalQueue.objects.create(name="Places", slug="places", status_filter=ApprovalStatus.PENDING)
        queue.content_types.add(ContentType.objects.get_for_model(City))
        self.role_request = RoleRequest.objects.create(
            user=self.member, requested_role=RoleRequest.RequestedRole.VENDOR, business_description="Tours"
        )
        city_type = ContentType.objects.get_for_model(City).id
        # URL name -> (url, the help anchor its page links to)
        self.pages = {
            "pages:staff_dashboard": (reverse("pages:staff_dashboard"), "the-staff-dashboard"),
            "trips_staff:dashboard": (reverse("trips_staff:dashboard"), "trips-overview"),
            "agent_desk:overview": (reverse("agent_desk:overview"), "travel-agent"),
            "staff:admin_account_list": (reverse("staff:admin_account_list"), "member-accounts"),
            "staff:admin_account_detail": (
                reverse("staff:admin_account_detail", args=[self.member.pk]),
                "member-accounts",
            ),
            "staff:admin_role_requests": (reverse("staff:admin_role_requests"), "role-requests"),
            "staff:admin_role_request_detail": (
                reverse("staff:admin_role_request_detail", args=[self.role_request.pk]),
                "role-requests",
            ),
            "approval_system:dashboard": (reverse("approval_system:dashboard"), "approving-submissions"),
            "approval_system:queue_detail": (
                reverse("approval_system:queue_detail", args=["places"]),
                "approving-submissions",
            ),
            "approval_system:review_item": (
                reverse("approval_system:review_item", args=[city_type, self.city.pk]),
                "approving-submissions",
            ),
            "approval_system:stats": (reverse("approval_system:stats"), "approving-submissions"),
            "admin_tools:import": (reverse("admin_tools:import"), "importing-and-exporting-the-catalogue"),
            # Preview and its "imported" page: covered in test_import_pages_link_their_help.
            "admin_tools:import_preview": (None, "importing-and-exporting-the-catalogue"),
        }

    def test_every_staff_view_is_listed(self):
        for name in staff_views():
            with self.subTest(view=name):
                self.assertTrue(name in self.pages or name in NOT_PAGES, f"{name}: add it to STAFF_PAGES or NOT_PAGES")
        self.assertEqual(set(self.pages) | set(NOT_PAGES), set(staff_views()))

    def test_visitors_sign_in_members_are_refused(self):
        for name, (url, _anchor) in self.pages.items():
            if url is None:
                continue
            with self.subTest(page=name):
                self.client.logout()
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("login"), response["Location"])
                self.client.force_login(self.member)
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_the_is_staff_flag_alone_is_not_staff(self):
        flagged = User.objects.create_user("flag", "f@example.com", "pw-1234-abcd", is_staff=True)
        self.client.force_login(flagged)
        self.assertEqual(self.client.get(reverse("approval_system:dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("pages:staff_dashboard")).status_code, 403)

    def test_each_page_links_its_help(self):
        guides = helpdocs.all_guides()
        self.client.force_login(self.staff)
        for name, (url, anchor) in self.pages.items():
            if url is None:
                continue
            with self.subTest(page=name):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                href = f"{GUIDE}#{anchor}"
                self.assertContains(response, f'href="{href}"')
                self.assertTrue(link_ok(href, guides), href)

    def test_import_pages_link_their_help(self):
        self.client.force_login(self.staff)
        rows = io.StringIO()
        writer = csv.writer(rows)
        writer.writerow(["name", "iso_code", "iso3_code", "continent"])
        writer.writerow(["Newland", "NL", "NLD", "Europe"])
        upload = SimpleUploadedFile("countries.csv", rows.getvalue().encode(), content_type="text/csv")
        self.client.post(reverse("admin_tools:import"), {"kind": "country", "file": upload})
        href = f'href="{GUIDE}#importing-and-exporting-the-catalogue"'
        self.assertContains(self.client.get(reverse("admin_tools:import_preview")), href)
        self.assertContains(self.client.post(reverse("admin_tools:import_preview")), href)


class StaffGroupTests(TestCase):
    def test_the_group_carries_the_permission(self):
        group = Group.objects.get(name=STAFF_GROUP)
        self.assertTrue(group.permissions.filter(codename="can_access_staff_dashboard").exists())

    def test_permissions_are_not_set_on_people_in_the_admin(self):
        request = RequestFactory().get("/")
        request.user = User.objects.create_superuser("boss", "b@example.com", "pw-1234-abcd")
        user_admin = admin.site._registry[User]
        fields = {f for _name, opts in user_admin.get_fieldsets(request, request.user) for f in opts["fields"]}
        self.assertIn("groups", fields)
        self.assertNotIn("user_permissions", fields)

    def test_the_migration_moves_everyone_with_staff_access_into_the_group(self):
        migration = importlib.import_module("apps.accounts.migrations.0020_staff_group")
        group = Group.objects.get(name=STAFF_GROUP)
        perm = Permission.objects.get(codename="can_access_staff_dashboard")
        direct = User.objects.create_user("direct", "d@example.com", "pw-1234-abcd")
        direct.user_permissions.add(perm)
        flagged = User.objects.create_user("flagged", "f@example.com", "pw-1234-abcd", is_staff=True)
        gone = User.objects.create_user("gone", "g@example.com", "pw-1234-abcd", is_staff=True, is_active=False)
        member = User.objects.create_user("member", "m@example.com", "pw-1234-abcd")

        migration.forwards(django_apps, None)

        self.assertEqual(set(group.user_set.all()), {direct, flagged})
        self.assertFalse(direct.user_permissions.exists())
        for user, expected in ((direct, True), (flagged, True), (gone, False), (member, False)):
            self.assertEqual(User.objects.get(pk=user.pk).can_access_staff, expected, user.username)

        migration.backwards(django_apps, None)
        self.assertFalse(Group.objects.filter(name=STAFF_GROUP).exists())
        self.assertTrue(User.objects.get(pk=direct.pk).user_permissions.filter(pk=perm.pk).exists())
