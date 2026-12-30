"""A visitor's "Your list" (docs/plans/done/visitor-shortlist.md VS1)."""

import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.core import mail
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.activities.models import Activity
from apps.approval_system.models import ApprovalStatus
from apps.bucketlists import shortlist
from apps.bucketlists.models import BucketListItem
from apps.core.testing import make_staff
from apps.events.models import Event

from .test_bucketlists import BucketFixture, User

PASSWORD = "pw-1234-abcd"


def add_url(kind, obj):
    return reverse("bucketlists:shortlist_add", args=[kind, obj.pk])


class ShortlistFixture(BucketFixture):
    def setUp(self):
        super().setUp()
        self.client.logout()

    def add(self, kind, obj, client=None, **data):
        return (client or self.client).post(add_url(kind, obj), data)

    def stored(self, client=None):
        return (client or self.client).session.get(shortlist.SESSION_KEY, {}).get("items", [])

    def messages_of(self, response):
        return [str(message) for message in get_messages(response.wsgi_request)]

    def four(self):
        return [("activity", self.activity), ("city", self.city), ("poi", self.poi), ("event", self.event)]

    def log_in(self, client=None, user="alice"):
        client = client or self.client
        return client.post(reverse("login"), {"username": user, "password": PASSWORD}, follow=True)


class VisitorTests(ShortlistFixture):
    def test_add_and_remove_each_kind(self):
        for kind, obj in self.four():
            self.add(kind, obj)
        self.assertEqual(self.stored(), [[kind, obj.pk] for kind, obj in self.four()])
        page = self.client.get(reverse("bucketlists:shortlist"))
        for _kind, obj in self.four():
            self.assertContains(page, obj.name)
        self.assertContains(page, "4 of 25")
        for kind, obj in self.four():
            self.client.post(reverse("bucketlists:shortlist_remove", args=[kind, obj.pk]))
        self.assertEqual(self.stored(), [])
        self.assertContains(self.client.get(reverse("bucketlists:shortlist")), "Nothing on your list yet")

    def test_the_button_on_each_page(self):
        pages = {
            "activity": reverse("activities:activity_detail", args=[self.activity.slug]),
            "city": reverse("locations:city_detail", args=[self.city.slug]),
            "poi": reverse("locations:poi_detail", args=[self.poi.slug]),
            "event": reverse("events:event_detail", args=[self.event.slug]),
        }
        for kind, obj in self.four():
            url = pages[kind]
            self.assertContains(self.client.get(url), add_url(kind, obj))
            response = self.add(kind, obj, next=url)
            self.assertRedirects(response, url)  # a visitor stays where they were
            page = self.client.get(url)
            self.assertContains(page, "On your list")
            self.assertNotContains(page, add_url(kind, obj))
        self.assertContains(self.client.get(pages["city"]), "Your list, 4 items")

    def test_only_what_a_visitor_may_see_can_be_added(self):
        private = Activity.objects.create(
            category=self.activity.category,
            name="Secret",
            description="d",
            created_by=self.bob,
            visibility="private",
            approval_status=ApprovalStatus.APPROVED,
        )
        self.city.approval_status = ApprovalStatus.PENDING
        self.city.save(update_fields=["approval_status"])
        self.assertEqual(self.add("activity", private).status_code, 404)
        self.assertEqual(self.add("city", self.city).status_code, 404)
        self.assertEqual(self.client.post(reverse("bucketlists:shortlist_add", args=["poi", 999999])).status_code, 404)
        self.assertEqual(self.client.post(reverse("bucketlists:shortlist_add", args=["trip", 1])).status_code, 404)
        self.assertEqual(self.stored(), [])

    def test_get_changes_nothing(self):
        self.assertEqual(self.client.get(add_url("city", self.city)).status_code, 405)

    def test_twice_keeps_one_and_the_26th_is_refused(self):
        self.add("city", self.city)
        self.add("city", self.city)
        self.assertEqual(len(self.stored()), 1)
        with patch.object(shortlist, "MAX_ITEMS", 2):
            self.add("poi", self.poi)
            response = self.add("event", self.event)
        self.assertEqual(len(self.stored()), 2)
        self.assertIn(shortlist.FULL_MESSAGE, self.messages_of(response))
        self.assertEqual(shortlist.MAX_ITEMS, 25)

    def test_an_item_that_stops_being_visible_drops_off(self):
        self.add("city", self.city)
        self.add("activity", self.activity)
        self.activity.visibility = "private"
        self.activity.save(update_fields=["visibility"])
        changed = self.client.session[shortlist.SESSION_KEY]["changed"]
        page = self.client.get(reverse("bucketlists:shortlist"))
        self.assertEqual([row["item"] for row in page.context["rows"]], [self.city])
        self.assertEqual(self.stored(), [["city", self.city.pk]])
        self.assertEqual(self.client.session[shortlist.SESSION_KEY]["changed"], changed)

    def test_it_expires_14_days_after_the_last_change(self):
        start = timezone.now()
        with patch("django.utils.timezone.now", return_value=start):
            self.add("city", self.city)
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=10)):
            self.add("poi", self.poi)  # restarts the clock
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=23)):
            self.assertContains(self.client.get(reverse("bucketlists:shortlist")), "2 of 25")
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=25)):
            self.assertContains(self.client.get(reverse("bucketlists:shortlist")), "Nothing on your list yet")

    def test_a_member_is_sent_to_their_bucket_list(self):
        self.client.force_login(self.alice)
        dashboard = reverse("bucketlists:dashboard")
        self.assertRedirects(self.client.get(reverse("bucketlists:shortlist")), dashboard)
        self.assertRedirects(self.add("city", self.city), dashboard)
        self.assertEqual(self.stored(), [])

    def test_other_bucket_list_pages_still_need_login(self):
        for name in ("dashboard", "item_add", "dates", "adventures", "categories", "albums"):
            response = self.client.get(reverse(f"bucketlists:{name}"))
            self.assertEqual(response.status_code, 302, name)
            self.assertIn(reverse("login"), response["Location"])

    def test_adding_is_rate_limited(self):
        with override_settings(RATELIMIT_ENABLED=True), patch("apps.core.ratelimit.hit", return_value=(False, 60)):
            self.assertEqual(self.add("city", self.city).status_code, 429)


class ClaimTests(ShortlistFixture):
    def sign_up(self, client, **extra):
        data = {
            "username": "newbie",
            "email": "newbie@example.com",
            "first_name": "New",
            "last_name": "Bie",
            "password1": "Correct-Horse-9",
            "password2": "Correct-Horse-9",
            "terms_accepted": "on",
        }
        return client.post(reverse("register"), {**data, **extra})

    @override_settings(SIGNUP_MODE="open")
    def test_sign_up_here_and_verify_elsewhere(self):
        for kind, obj in self.four():
            self.add(kind, obj)
        self.sign_up(self.client)
        user = User.objects.get(username="newbie")
        self.assertFalse(user.is_active)
        self.assertEqual(BucketListItem.objects.filter(user=user).count(), 4)
        self.assertEqual(len(self.stored()), 4)  # kept until login, so an abandoned sign-up loses nothing
        link = re.search(r"http://testserver(\S+)", mail.outbox[-1].body).group(1)
        phone = Client()
        phone.get(link)
        phone.post(reverse("login"), {"username": "newbie", "password": "Correct-Horse-9"})
        self.assertEqual(BucketListItem.objects.filter(user=user).count(), 4)

    def test_login_merges_skipping_duplicates_and_empties_the_list(self):
        BucketListItem.objects.create(user=self.alice, city=self.city)
        self.add("city", self.city)
        self.add("poi", self.poi)
        response = self.log_in()
        self.assertEqual(BucketListItem.objects.filter(user=self.alice).count(), 2)
        added = [text for text in self.messages_of(response) if text.startswith("Added from your list")]
        self.assertEqual(added, ["Added from your list to your bucket list: “Old Bridge”."])
        self.assertEqual(self.stored(), [])

    def test_an_event_dates_the_goal_for_its_activity(self):
        self.event.related_activity = self.activity
        self.event.save()
        goal = BucketListItem.objects.create(user=self.alice, activity=self.activity)
        self.add("event", self.event)
        self.log_in()
        goal.refresh_from_db()
        self.assertEqual(goal.event, self.event)
        self.assertEqual(BucketListItem.objects.filter(user=self.alice).count(), 1)

    def test_the_message_names_each_event_of_the_same_activity(self):
        self.event.related_activity = self.activity
        self.event.save()
        encore = Event.objects.create(
            name="Encore Night",
            category=self.event.category,
            description="d",
            city=self.city,
            related_activity=self.activity,
            start_date=self.event.start_date + timedelta(days=1),
            approval_status=ApprovalStatus.APPROVED,
        )
        self.add("event", self.event)
        self.add("event", encore)
        response = self.log_in()
        self.assertIn(
            "Added from your list to your bucket list: “Ridge Walk” (Jazz Night), “Ridge Walk” (Encore Night).",
            self.messages_of(response),
        )

    def test_an_activity_and_its_event_make_one_goal(self):
        self.event.related_activity = self.activity
        self.event.save()
        self.add("event", self.event)
        self.add("activity", self.activity)
        self.log_in()
        goal = BucketListItem.objects.get(user=self.alice)
        self.assertEqual((goal.activity, goal.event), (self.activity, self.event))

    @override_settings(SIGNUP_MODE="open")
    def test_an_error_while_claiming_stops_neither_sign_up_nor_login(self):
        self.add("city", self.city)
        with patch("apps.bucketlists.shortlist.add_to_list", side_effect=RuntimeError("boom")):
            with self.assertLogs("apps.bucketlists.signals", "ERROR"):
                self.assertRedirects(self.sign_up(self.client), reverse("registration_complete"))
            with self.assertLogs("apps.bucketlists.signals", "ERROR"):
                response = self.log_in()
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        self.assertTrue(User.objects.filter(username="newbie").exists())
        self.assertEqual(len(self.stored()), 1)  # kept for next time

    def test_an_account_made_by_staff_does_not_get_the_staff_members_list(self):
        self.add("city", self.city)
        session = self.client.session[shortlist.SESSION_KEY]
        self.client.force_login(make_staff(self.alice))
        BucketListItem.objects.all().delete()
        held = self.client.session
        held[shortlist.SESSION_KEY] = session
        held.save()
        self.sign_up(self.client)
        self.assertTrue(User.objects.filter(username="newbie").exists())
        self.assertFalse(BucketListItem.objects.filter(user__username="newbie").exists())
