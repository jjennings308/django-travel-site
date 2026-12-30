"""The travel agent's page (docs/plans/travel-agent.md TA1)."""

import io
import shutil
import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.agent_desk.models import AgentProfile
from apps.core.testing import make_staff
from apps.locations.models import City, Country
from apps.vendors.models import Vendor, VendorType

User = get_user_model()


class AgentFixture(TestCase):
    def setUp(self):
        country = Country.objects.create(name="Testland", slug="testland", iso_code="TL", iso3_code="TLD")
        self.city = City.objects.create(name="Testville", slug="testville", country=country, latitude=1, longitude=2)
        self.vendor = Vendor.objects.create(
            name="Pat Planner",
            vendor_type=VendorType.objects.get(name="Travel agent"),
            city=self.city,
            description="Twenty years of rail holidays.",
            address="",
            phone="+1 555 0111",
            email="pat@example.com",
        )
        self.agent_user = User.objects.create_user("pat", "pat@login.example", "pw-1234-abcd")
        self.profile = AgentProfile.objects.create(
            vendor=self.vendor,
            user=self.agent_user,
            specialties="Rail\nCruises",
            credentials="IATAN card",
            host_agency="Host Co",
            how_paid="Paid by suppliers.",
            emergency_phone="+1 555 0199",
            states_served=["PA", "OH"],
            is_active=True,
        )
        self.url = reverse("agent_desk:agent")

    def change(self, **fields):
        AgentProfile.objects.filter(pk=self.profile.pk).update(**fields)


class AgentPageTests(AgentFixture):
    def test_a_visitor_sees_the_agent_and_is_asked_to_sign_up(self):
        page = self.client.get(self.url)
        for text in ("Pat Planner", "Twenty years", "Rail", "IATAN card", "Host Co", "Paid by suppliers."):
            self.assertContains(page, text)
        self.assertContains(page, "Replies within 2 business days.")
        self.assertContains(page, "Create an account to ask for help")
        self.assertContains(page, reverse("register") + "?next=")

    def test_no_phone_email_or_address_is_shown(self):
        page = self.client.get(self.url)
        for private in ("555 0111", "555 0199", "pat@example.com", "pat@login.example"):
            self.assertNotContains(page, private)

    def test_a_member_is_offered_the_request_form(self):
        self.client.force_login(User.objects.create_user("mem", "mem@example.com", "pw-1234-abcd"))
        page = self.client.get(self.url)
        self.assertNotContains(page, "Create an account to ask for help")
        self.assertContains(page, reverse("agent_desk:ask"))

    def test_hidden_until_switched_on_except_to_staff(self):
        self.change(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_login(self.agent_user)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_login(make_staff(User.objects.create_user("boss", "boss@example.com", "pw")))
        self.assertContains(self.client.get(self.url), "data-preview")

    def test_an_inactive_business_or_account_hides_the_page(self):
        Vendor.objects.filter(pk=self.vendor.pk).update(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        Vendor.objects.filter(pk=self.vendor.pk).update(is_active=True)
        self.agent_user.is_active = False
        self.agent_user.save()
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_away_notice_with_a_return_date(self):
        back = timezone.localdate() + timedelta(days=5)
        self.change(is_away=True, back_on=back)
        self.assertContains(self.client.get(self.url), "New requests are paused.")
        self.assertContains(self.client.get(self.url), "until")
        self.change(back_on=timezone.localdate() - timedelta(days=1))
        self.assertNotContains(self.client.get(self.url), "until")

    def test_linked_from_about_and_the_sitemap_only_while_on(self):
        for url in (reverse("pages:about"), reverse("sitemap")):
            self.assertContains(self.client.get(url), self.url)
        self.change(is_active=False)
        for url in (reverse("pages:about"), reverse("sitemap")):
            self.assertNotContains(self.client.get(url), self.url)


class AgentRuleTests(AgentFixture):
    def test_a_staff_account_cannot_be_the_agent(self):
        self.profile.user = make_staff(User.objects.create_user("boss", "boss@example.com", "pw"))
        with self.assertRaises(ValidationError) as caught:
            self.profile.full_clean()
        self.assertIn("user", caught.exception.message_dict)

    def test_it_cannot_be_switched_on_without_a_login(self):
        self.profile.user = None
        with self.assertRaises(ValidationError) as caught:
            self.profile.full_clean()
        self.assertIn("is_active", caught.exception.message_dict)

    def test_it_cannot_be_switched_on_with_no_states(self):
        self.profile.states_served = []
        with self.assertRaises(ValidationError) as caught:
            self.profile.full_clean()
        self.assertIn("states", caught.exception.message_dict["is_active"][0])
        self.profile.is_active = False
        self.profile.full_clean()  # switched off, none is fine

    def test_only_real_state_codes_are_accepted(self):
        self.profile.states_served = ["ZZ"]
        with self.assertRaises(ValidationError):
            self.profile.full_clean()

    def test_the_monthly_limit_starts_at_20(self):
        self.assertEqual(self.profile.monthly_limit, 20)


class StatesAndAgencyTests(AgentFixture):
    def test_the_states_are_named_on_the_page(self):
        self.assertContains(self.client.get(self.url), "Ohio, Pennsylvania")

    def test_a_switched_on_page_with_no_states_stays_hidden(self):
        self.change(states_served=[])
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_a_host_agency_is_mentioned_only_when_there_is_one(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Host Co")
        self.assertContains(page, "their host agency")
        self.change(host_agency="")
        page = self.client.get(self.url)
        self.assertNotContains(page, "host agency")
        self.assertContains(page, "with them and the travel suppliers")


class AgentAdminTests(AgentFixture):
    def setUp(self):
        super().setUp()
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        overrides = override_settings(MEDIA_ROOT=media)
        overrides.enable()
        self.addCleanup(overrides.disable)

    def test_a_photo_uploaded_in_the_admin_shows_on_the_page(self):
        self.client.force_login(User.objects.create_superuser("root", "root@example.com", "pw-1234-abcd"))
        data = io.BytesIO()
        Image.new("RGB", (40, 40)).save(data, "JPEG")
        response = self.client.post(
            reverse("admin:agent_desk_agentprofile_change", args=[self.profile.pk]),
            {
                "vendor": self.vendor.pk,
                "user": self.agent_user.pk,
                "is_active": "on",
                "states_served": ["PA", "NY"],
                "monthly_limit": "20",
                "picture": SimpleUploadedFile("pat.jpg", data.getvalue(), "image/jpeg"),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.profile.refresh_from_db()
        self.assertIsNotNone(self.profile.featured_media)
        self.assertEqual(sorted(self.profile.states_served), ["NY", "PA"])
        self.assertContains(self.client.get(self.url), self.profile.featured_media.file.url)
