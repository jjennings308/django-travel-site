"""Changing your email (decided by James 2026-12-06): Settings → Change email asks for the new address and the
password, mails a link to the new address, and only opening that link changes the account; the old address then gets
a notice."""

import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail, signing
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts import services

User = get_user_model()
PASSWORD = "pw-1234-abcd"
CHANGE = reverse("change_email")


class Fixture(TestCase):
    def setUp(self):
        self.ada = User.objects.create_user("ada", "ada@oldisp.net", PASSWORD, first_name="Ada")
        User.objects.create_user("bo", "bo@example.com", PASSWORD)

    def request(self, new_email, password=PASSWORD):
        self.client.force_login(self.ada)
        return self.client.post(CHANGE, {"new_email": new_email, "current_password": password})

    def link(self):
        """The confirm link from the last email."""
        return re.search(r"https?://[^\s]+/accounts/email/confirm/[^\s/]+/", mail.outbox[-1].body).group(0)


class RequestTests(Fixture):
    def test_settings_links_the_page(self):
        self.client.force_login(self.ada)
        html = self.client.get(reverse("settings")).content.decode()
        self.assertIn(f'href="{CHANGE}"', html)
        self.assertNotIn("Coming soon", html)

    def test_signed_out_goes_to_log_in(self):
        self.assertRedirects(
            self.client.get(CHANGE), f"{reverse('login')}?next={CHANGE}", fetch_redirect_response=False
        )

    def test_refusals_send_nothing(self):
        for new_email, password, error in (
            ("ada@newisp.net", "wrong-password", "That password isn"),
            ("ADA@oldisp.net", PASSWORD, "already your email address"),
            ("Bo@Example.com", PASSWORD, "Another account already uses"),
            ("not-an-address", PASSWORD, "valid email"),
        ):
            with self.subTest(new_email):
                response = self.request(new_email, password)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, error)
        self.assertEqual(mail.outbox, [])
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.email, "ada@oldisp.net")

    def test_a_link_goes_to_the_new_address_and_nothing_changes_yet(self):
        response = self.request("Ada@NewISP.net")
        self.assertRedirects(response, reverse("change_email_sent"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ada@newisp.net"])  # stored in lower case, like sign-up
        self.assertIn("/accounts/email/confirm/", mail.outbox[0].body)
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.email, "ada@oldisp.net")
        sent = self.client.get(reverse("change_email_sent"))
        self.assertContains(sent, "ada@newisp.net")
        self.assertContains(sent, "ada@oldisp.net")


class ConfirmTests(Fixture):
    def test_the_link_changes_the_email_and_tells_the_old_address(self):
        self.request("ada@newisp.net")
        link = self.link()
        response = self.client.get(link)
        self.assertRedirects(response, reverse("settings"), fetch_redirect_response=False)
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.email, "ada@newisp.net")
        notice = mail.outbox[-1]
        self.assertEqual(notice.to, ["ada@oldisp.net"])
        self.assertIn("a…@newisp.net", notice.body)  # masked
        self.assertNotIn("ada@newisp.net", notice.body)
        self.assertNotIn("/accounts/email/confirm/", notice.body)  # no link that acts on the account

    def test_works_signed_out_and_only_once(self):
        self.request("ada@newisp.net")
        link = self.link()
        self.client.logout()
        self.assertRedirects(self.client.get(link), reverse("login"), fetch_redirect_response=False)
        again = self.client.get(link)
        self.assertContains(again, 'data-change-email-invalid="used"')
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.email, "ada@newisp.net")

    def test_log_in_with_the_new_address(self):
        self.request("ada@newisp.net")
        self.client.get(self.link())
        self.client.logout()
        self.assertTrue(self.client.login(username="ada@newisp.net", password=PASSWORD))

    def test_expired(self):
        self.request("ada@newisp.net")
        link = self.link()
        later = signing.time.time() + timedelta(days=services.EMAIL_CHANGE_DAYS, minutes=1).total_seconds()
        with mock.patch("django.core.signing.time.time", return_value=later):
            response = self.client.get(link)
        self.assertContains(response, 'data-change-email-invalid="expired"')
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.email, "ada@oldisp.net")

    def test_tampered(self):
        self.request("ada@newisp.net")
        response = self.client.get(self.link()[:-3] + "xx/")
        self.assertContains(response, 'data-change-email-invalid="invalid"', status_code=400)
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.email, "ada@oldisp.net")

    def test_address_taken_meanwhile(self):
        self.request("ada@newisp.net")
        User.objects.create_user("cy", "ADA@newisp.net", PASSWORD)
        self.assertContains(self.client.get(self.link()), 'data-change-email-invalid="taken"')
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.email, "ada@oldisp.net")

    def test_no_notice_to_a_placeholder_address(self):
        User.objects.filter(pk=self.ada.pk).update(email="ada@noemail.invalid")
        self.ada.refresh_from_db()
        self.request("ada@newisp.net")
        sent = len(mail.outbox)
        self.client.get(self.link())
        self.assertEqual(len(mail.outbox), sent)  # nothing new
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.email, "ada@newisp.net")


class PlumbingTests(Fixture):
    def test_confirm_link_has_no_analytics(self):
        from apps.core.context_processors import ANALYTICS_SKIP

        self.assertTrue("/accounts/email/confirm/abc/".startswith(ANALYTICS_SKIP))

    @override_settings(LEGAL_ACCEPTANCE_REQUIRED=True, TERMS_VERSION="2099-01-01")
    def test_out_of_date_terms_dont_swallow_the_link(self):
        self.request("ada@newisp.net")
        response = self.client.get(self.link())
        self.assertRedirects(response, reverse("settings"), fetch_redirect_response=False)
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.email, "ada@newisp.net")
