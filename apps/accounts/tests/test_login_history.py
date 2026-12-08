"""Login history (decided by James 2026-12-07): every sign-in and every failed attempt on a real account is recorded
with time, IP address and browser; members see theirs in Settings, staff on the account page; kept 90 days."""

from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.devices import describe
from apps.accounts.models import LoginEvent
from apps.accounts.services import LOGIN_HISTORY_DAYS, prune_login_history
from apps.core.testing import make_staff

User = get_user_model()
PASSWORD = "pw-1234-abcd"
LOGIN = reverse("login")
FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.1 Mobile/15E148 Safari/604.1"
)


class Fixture(TestCase):
    def setUp(self):
        self.ada = User.objects.create_user("ada", "ada@example.com", PASSWORD)

    def sign_in(self, username, password=PASSWORD, agent=FIREFOX, ip="203.0.113.7"):
        return self.client.post(
            LOGIN, {"username": username, "password": password}, HTTP_USER_AGENT=agent, HTTP_X_REAL_IP=ip
        )


class RecordingTests(Fixture):
    def test_a_sign_in_is_recorded(self):
        self.sign_in("ada")
        event = LoginEvent.objects.get()
        self.assertEqual((event.user, event.succeeded, event.reason), (self.ada, True, ""))
        self.assertEqual(event.ip, "203.0.113.7")
        self.assertEqual(event.user_agent, FIREFOX)
        self.assertEqual(event.device, "Firefox on Windows")

    def test_signing_in_by_email(self):
        self.sign_in("ADA@example.com")
        self.assertTrue(LoginEvent.objects.get().succeeded)

    def test_a_wrong_password_on_a_real_account(self):
        for name in ("ada", "Ada", "ada@EXAMPLE.com"):
            self.sign_in(name, password="not-it")
        events = LoginEvent.objects.all()
        self.assertEqual(events.count(), 3)
        self.assertTrue(all(e.user == self.ada and not e.succeeded and e.reason == "wrong_password" for e in events))

    def test_an_inactive_account(self):
        User.objects.filter(pk=self.ada.pk).update(is_active=False)
        self.sign_in("ada")
        self.assertEqual(LoginEvent.objects.get().reason, "inactive")

    def test_an_unknown_name_stores_nothing(self):
        self.sign_in("nobody-here", password="secret-typed")
        self.sign_in("hunter2-oops", password="x")  # a password typed in the name box
        self.assertFalse(LoginEvent.objects.exists())

    def test_nothing_typed_is_kept(self):
        self.sign_in("ada", password="s3cret-wrong")
        for event in LoginEvent.objects.values():
            self.assertNotIn("s3cret-wrong", str(event))

    def test_a_bad_address_header_is_stored_as_unknown(self):
        self.sign_in("ada", ip="not-an-ip")
        self.assertIsNone(LoginEvent.objects.get().ip)

    def test_a_recording_failure_never_stops_the_sign_in(self):
        with mock.patch("apps.accounts.models.LoginEvent.objects.create", side_effect=RuntimeError("db down")):
            response = self.sign_in("ada")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.ada.pk)


class DeviceTests(TestCase):
    def test_describe(self):
        for agent, expected in (
            (FIREFOX, "Firefox on Windows"),
            (IPHONE, "Safari on iPhone"),
            (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36",
                "Chrome on Mac",
            ),
            (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 "
                "Safari/537.36 Edg/131.0.0.0",
                "Edge on Windows",
            ),
            (
                "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 "
                "Mobile Safari/537.36",
                "Chrome on Android",
            ),
            ("curl/8.5.0", "Unknown browser"),
            ("", "Unknown browser"),
        ):
            with self.subTest(expected):
                self.assertEqual(describe(agent), expected)


class PageTests(Fixture):
    def test_settings_shows_your_own_recent_sign_ins(self):
        bo = User.objects.create_user("bo", "bo@example.com", PASSWORD)
        LoginEvent.objects.create(user=bo, ip="198.51.100.9", user_agent=IPHONE)
        for n in range(12):
            LoginEvent.objects.create(user=self.ada, ip="203.0.113.7", user_agent=FIREFOX)
        LoginEvent.objects.create(user=self.ada, succeeded=False, reason="wrong_password", ip="192.0.2.1")
        self.client.force_login(self.ada)
        html = self.client.get(reverse("settings")).content.decode()
        self.assertIn("Recent sign-ins", html)
        self.assertEqual(html.count("data-login-event="), 10)
        self.assertIn('data-login-event="failed"', html)
        self.assertIn("192.0.2.1", html)
        self.assertNotIn("198.51.100.9", html)  # someone else's

    def test_staff_see_an_accounts_sign_ins(self):
        LoginEvent.objects.create(user=self.ada, ip="203.0.113.7", user_agent=FIREFOX)
        LoginEvent.objects.create(user=self.ada, succeeded=False, reason="wrong_password", ip="192.0.2.1")
        old = LoginEvent.objects.create(user=self.ada, succeeded=False, reason="wrong_password")
        LoginEvent.objects.filter(pk=old.pk).update(at=timezone.now() - timedelta(days=2))
        url = reverse("staff:admin_account_detail", args=[self.ada.pk])
        self.client.force_login(self.ada)
        self.assertEqual(self.client.get(url).status_code, 403)  # members can't look
        self.client.force_login(make_staff(User.objects.create_user("sam", "sam@example.com", PASSWORD)))
        html = self.client.get(url).content.decode()
        self.assertIn('id="sign-ins"', html)
        self.assertIn("1 failed in the past 24 hours", html)
        self.assertIn("192.0.2.1", html)
        self.assertIn("Firefox on Windows", html)


class KeepingTests(Fixture):
    def test_prune_keeps_ninety_days(self):
        new = LoginEvent.objects.create(user=self.ada)
        old = LoginEvent.objects.create(user=self.ada)
        LoginEvent.objects.filter(pk=old.pk).update(at=timezone.now() - timedelta(days=LOGIN_HISTORY_DAYS, hours=1))
        out = StringIO()
        call_command("prune_login_history", "--dry-run", stdout=out)
        self.assertIn("Would delete 1 sign-in record.", out.getvalue())
        self.assertEqual(LoginEvent.objects.count(), 2)
        self.assertEqual(prune_login_history(), 1)
        self.assertEqual(list(LoginEvent.objects.values_list("pk", flat=True)), [new.pk])

    def test_deleting_an_account_deletes_its_history(self):
        LoginEvent.objects.create(user=self.ada)
        self.ada.delete()
        self.assertFalse(LoginEvent.objects.exists())
