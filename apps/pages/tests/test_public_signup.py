"""What has to hold before sign-up opens to the public (docs/plans/done/visitor-shortlist.md VS2)."""

import io
from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.activities.models import Activity, ActivityCategory
from apps.approval_system.models import ApprovalStatus
from apps.bucketlists.models import BucketListItem
from apps.core.testing import make_staff
from apps.locations.models import City, Country
from apps.trips.models import Traveler, Trip, TripGrant, TripRole

User = get_user_model()


def sign_up(client, username="newbie", first="John", last="Fowler"):
    return client.post(
        reverse("register"),
        {
            "username": username,
            "email": f"{username}@example.com",
            "first_name": first,
            "last_name": last,
            "password1": "a-Long-pass-9876",
            "password2": "a-Long-pass-9876",
            "terms_accepted": "on",
        },
    )


@override_settings(SIGNUP_MODE="open")
class TravellerLinkTests(TestCase):
    def setUp(self):
        self.john = Traveler.objects.create(name="John Fowler", passport_number="X1234567")

    def test_a_stranger_with_the_same_name_gets_a_new_record(self):
        sign_up(self.client)
        user = User.objects.get(username="newbie")
        self.john.refresh_from_db()
        self.assertIsNone(self.john.user)
        mine = Traveler.objects.get(user=user)
        self.assertEqual((mine.name, mine.passport_number), ("John Fowler", ""))

    def test_an_account_staff_create_still_links_by_name(self):
        self.client.force_login(make_staff(User.objects.create_user("boss", "boss@example.com", "pw")))
        sign_up(self.client)
        self.john.refresh_from_db()
        self.assertEqual(self.john.user, User.objects.get(username="newbie"))


class LimitTests(TestCase):
    def test_sign_up_resend_and_password_reset_are_limited(self):
        with override_settings(RATELIMIT_ENABLED=True), patch("apps.core.ratelimit.hit", return_value=(False, 60)):
            for name in ("register", "resend_verification", "password_reset"):
                self.assertEqual(self.client.post(reverse(name), {}).status_code, 429, name)

    def test_resend_says_the_same_for_any_address(self):
        User.objects.create_user("una", "una@example.com", "pw-1234-abcd", is_verified=False)
        texts = []
        for email in ("una@example.com", "nobody@example.com"):
            response = self.client.post(reverse("resend_verification"), {"email": email})
            texts.append([str(message) for message in get_messages(response.wsgi_request)][-1])
        self.assertEqual(texts[0], texts[1])
        self.assertEqual(len(mail.outbox), 1)


class NewAccountTests(TestCase):
    def test_a_new_accounts_submission_waits_for_approval(self):
        self.client.force_login(User.objects.create_user("new", "new@example.com", "pw-1234-abcd"))
        category = ActivityCategory.objects.create(name="Hiking", slug="hiking")
        self.client.post(
            reverse("activities:activity_quick_add"),
            {"name": "Spam Walk", "category": category.pk, "description": "d", "visibility": "public"},
        )
        activity = Activity.objects.get(name="Spam Walk")
        self.assertNotEqual(activity.approval_status, ApprovalStatus.APPROVED)
        self.client.logout()
        self.assertEqual(
            self.client.get(reverse("activities:activity_detail", args=[activity.slug])).status_code, 403
        )  # hidden


class PruneUnverifiedTests(TestCase):
    def account(self, username, age=31, **fields):
        fields.setdefault("is_active", False)
        user = User.objects.create_user(username, f"{username}@example.com", "pw-1234-abcd", **fields)
        User.objects.filter(pk=user.pk).update(date_joined=timezone.now() - timedelta(days=age))
        return User.objects.get(pk=user.pk)

    def prune(self, *args):
        out = io.StringIO()
        call_command("prune_unverified_accounts", *args, stdout=out)
        return out.getvalue()

    def test_dry_run_by_default(self):
        self.account("old")
        self.assertIn("Would delete old", self.prune())
        self.assertTrue(User.objects.filter(username="old").exists())

    def test_apply_deletes_the_account_its_goals_and_its_empty_traveller(self):
        country = Country.objects.create(name="Testland", slug="testland", iso_code="TL", iso3_code="TLD")
        city = City.objects.create(name="Testville", slug="testville", country=country, latitude=1, longitude=2)
        old = self.account("old")
        BucketListItem.objects.create(user=old, city=city)
        self.prune("--apply")
        self.assertFalse(User.objects.filter(username="old").exists())
        self.assertFalse(BucketListItem.objects.exists())
        self.assertFalse(Traveler.objects.filter(name="old").exists())

    def test_everyone_else_is_kept(self):
        self.account("recent", age=29)
        self.account("verified", is_verified=True)
        self.account("active", is_active=True)
        self.account("used", last_login=timezone.now())
        self.account("staffer", is_staff=True)
        invited = self.account("invited")
        trip = Trip.objects.create(name="Rome", start_date=date(2027, 5, 1), end_date=date(2027, 5, 2))
        TripGrant.objects.create(trip=trip, user=invited, role=TripRole.VIEWER)
        self.prune("--apply")
        self.assertEqual(User.objects.count(), 6)

    def test_a_traveller_holding_details_is_left_as_it_was(self):
        old = self.account("old")
        Traveler.objects.filter(user=old).update(passport_number="X1234567")
        self.prune("--apply")
        kept = Traveler.objects.get(name="old")
        self.assertEqual((kept.user, kept.passport_number), (None, "X1234567"))
