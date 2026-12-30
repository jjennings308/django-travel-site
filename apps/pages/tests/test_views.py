from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone


class PageViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="traveler", email="traveler@example.com", password="pw-for-tests-only"
        )

    def test_home_renders_for_anonymous(self):
        response = self.client.get(reverse("pages:home"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "pages/home.html")

    @override_settings(SIGNUP_MODE="invite")
    def test_home_is_honest_while_sign_up_is_by_invitation(self):
        page = self.client.get(reverse("pages:home"))
        self.assertContains(page, "Enter sign-up code")
        self.assertContains(page, "An example day, not a real trip.")
        for open_claim in ("Get Started Free", "Create Free Account", "Free to use", "Sign up for free"):
            self.assertNotContains(page, open_claim)
        self.assertNotContains(page, "Create an account")
        self.assertContains(page, "No code? Ask whoever planned the trip")  # a visitor with no code has somewhere to go

    @override_settings(SIGNUP_MODE="open")
    def test_home_offers_an_account_when_sign_up_is_open(self):
        page = self.client.get(reverse("pages:home"))
        self.assertContains(page, "Create an account")
        self.assertNotContains(page, "Enter sign-up code")

    @override_settings(SIGNUP_MODE="open")
    def test_home_hero_leads_with_sign_up_then_the_list(self):
        page = self.client.get(reverse("pages:home"))
        register = reverse("register")
        self.assertContains(page, f'href="{register}" class="sbl-btn sbl-btn-primary sbl-btn-lg">Create an account</a>')
        self.assertContains(page, 'href="#list"')
        self.assertContains(page, 'id="list"')

    def test_home_shows_the_five_times_of_the_example_day(self):
        page = self.client.get(reverse("pages:home"))
        self.assertContains(page, "Day 3 in Florence")
        self.assertContains(page, "An example day, not a real trip.")
        for time in ("08:10", "10:45", "11:30", "13:30", "19:40"):
            self.assertContains(page, time)
        self.assertContains(page, "aria-pressed", count=5 * 2)  # the server's value and Alpine's binding

    def test_home_header_links_to_the_visitors_list_once_it_holds_something(self):
        self.assertRegex(self.client.get(reverse("pages:home")).content.decode(), r"data-your-list hidden")
        session = self.client.session
        session["shortlist"] = {"items": [["city", 1]], "changed": timezone.now().isoformat()}
        session.save()
        page = self.client.get(reverse("pages:home"))
        self.assertContains(page, "data-your-list>")
        self.assertContains(page, reverse("bucketlists:shortlist"))

    def test_home_redirects_authenticated_to_dashboard(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("pages:home"))
        self.assertRedirects(response, reverse("pages:dashboard"))

    def test_dashboard_requires_login(self):
        response = self.client.get(reverse("pages:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_dashboard_renders(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("pages:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "pages/dashboard.html")

    def test_about_renders(self):
        response = self.client.get(reverse("pages:about"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "pages/about.html")
