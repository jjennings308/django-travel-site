"""Requests, conversations and alerts (docs/plans/travel-agent.md TA2), one class per "done when" line."""

import shutil
import tempfile
from datetime import date, datetime, timedelta
from unittest import mock

from django.contrib.auth.models import Group
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.agent_desk import services
from apps.agent_desk.models import ConversationView, HelpRequest, Message
from apps.bucketlists.models import BucketListItem
from apps.core.testing import make_staff
from apps.notifications.models import Notification
from apps.trips.models import Trip

from .test_agent_page import AgentFixture, User

PDF = b"%PDF-1.4 quote"
Stage = HelpRequest.Stage


def member(name, **fields):
    return User.objects.create_user(name, f"{name}@example.com", "pw-1234-abcd", **fields)


class RequestFixture(AgentFixture):
    def setUp(self):
        super().setUp()
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        overrides = override_settings(PRIVATE_MEDIA_ROOT=folder)
        overrides.enable()
        self.addCleanup(overrides.disable)
        self.mem = member("mem", first_name="Morgan")
        self.other = member("other")
        self.staff = make_staff(member("boss"))
        self.trip = self.make_trip(self.mem)

    def make_trip(self, owner, name="Secret Lisbon", end_in=40):
        today = timezone.localdate()
        trip = Trip.objects.create(
            name=name, start_date=today + timedelta(days=end_in - 5), end_date=today + timedelta(days=end_in)
        )
        Trip.objects.filter(pk=trip.pk).update(created_by=owner)
        trip.refresh_from_db()
        return trip

    def data(self, **changes):
        data = {
            "trip": self.trip.pk,
            "what_help": "Flights please",
            "contact": "Text me",
            "home_state": "PA",
            "is_adult": "on",
            "accepts_notice": "on",
        }
        data.update(changes)
        return {key: value for key, value in data.items() if value is not None}

    def send(self, user=None, **changes):
        self.client.force_login(user or self.mem)
        return self.client.post(reverse("agent_desk:ask"), self.data(**changes))

    def sent(self, **changes):
        self.send(**changes)
        return HelpRequest.objects.get()

    def page(self, request, user):
        self.client.force_login(user)
        return self.client.get(reverse("agent_desk:request", args=[request.pk]))

    def act(self, request, user, action, **extra):
        self.client.force_login(user)
        return self.client.post(reverse("agent_desk:stage", args=[request.pk]), {"action": action, **extra})

    def say(self, request, user, **data):
        self.client.force_login(user)
        return self.client.post(reverse("agent_desk:request", args=[request.pk]), {"body": "Hello", **data})


class AccessTests(RequestFixture):
    def test_a_visitor_is_sent_to_login(self):
        request = self.sent()
        self.client.logout()
        for url in (
            reverse("agent_desk:ask"),
            reverse("agent_desk:requests"),
            reverse("agent_desk:desk"),
            reverse("agent_desk:overview"),
            reverse("agent_desk:request", args=[request.pk]),
            reverse("agent_desk:attachment", args=[request.pk, 1]),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertIn(reverse("login"), response.url)

    def test_another_member_gets_404_for_request_messages_and_files(self):
        request = self.sent()
        self.say(request, self.agent_user, attachment=SimpleUploadedFile("q.pdf", PDF))
        message = Message.objects.get()
        file_url = reverse("agent_desk:attachment", args=[request.pk, message.pk])
        for user in (self.mem, self.agent_user):
            self.client.force_login(user)
            response = self.client.get(file_url)
            self.assertEqual(b"".join(response.streaming_content), PDF)
        self.assertEqual(self.page(request, self.other).status_code, 404)
        self.assertEqual(self.say(request, self.other).status_code, 404)
        self.assertEqual(self.act(request, self.other, "withdraw").status_code, 404)
        self.assertEqual(self.client.get(file_url).status_code, 404)
        self.assertEqual(Message.objects.count(), 1)

    def test_a_file_is_only_served_from_its_own_request(self):
        request = self.sent()
        self.say(request, self.agent_user, attachment=SimpleUploadedFile("q.pdf", PDF))
        self.send(self.other, trip=self.make_trip(self.other).pk)
        theirs = HelpRequest.objects.get(member=self.other)
        url = reverse("agent_desk:attachment", args=[theirs.pk, Message.objects.get().pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_staff_give_a_reason_before_reading(self):
        request = self.sent()
        self.say(request, self.mem, body="Private words")
        first = self.page(request, self.staff)
        self.assertNotContains(first, "Private words")
        url = reverse("agent_desk:request", args=[request.pk])
        self.client.post(url, {"reason": ""})
        self.assertFalse(ConversationView.objects.exists())
        self.client.post(url, {"reason": "A complaint"})
        view = ConversationView.objects.get()
        self.assertEqual((view.staff, view.reason), (self.staff, "A complaint"))
        self.assertContains(self.client.get(url), "Private words")
        self.assertEqual(self.client.post(url, {"body": "From staff"}).status_code, 403)

    def test_the_overview_shows_no_message_text(self):
        request = self.sent()
        self.say(request, self.mem, body="Private words")
        self.client.force_login(self.staff)
        page = self.client.get(reverse("agent_desk:overview"))
        self.assertContains(page, f"#{request.pk}")
        self.assertNotContains(page, "Private words")
        self.assertNotContains(page, "Flights please")
        self.client.force_login(self.mem)
        self.assertEqual(self.client.get(reverse("agent_desk:overview")).status_code, 403)


class StartingTests(RequestFixture):
    def test_a_request_records_the_notice(self):
        request = self.sent()
        self.assertEqual(request.notice_version, services.NOTICE_VERSION)
        self.assertIsNotNone(request.notice_accepted_at)
        self.assertEqual((request.member, request.trip, request.stage), (self.mem, self.trip, Stage.NEW))

    def test_only_the_creator_can_start_one_for_a_trip(self):
        self.send(self.other)
        self.assertFalse(HelpRequest.objects.exists())
        details = {"trip": self.trip, "home_state": "PA", "what_help": "x", "contact": "y"}
        with self.assertRaises(services.Refused):
            services.open_request(self.other, self.profile, details)

    def test_a_second_open_request_for_a_trip_is_refused(self):
        request = self.sent()
        self.send()
        self.assertEqual(HelpRequest.objects.count(), 1)
        with self.assertRaises(services.Refused):
            services.open_request(self.mem, self.profile, {"trip": self.trip, "home_state": "PA"})
        self.act(request, self.mem, "withdraw")
        self.send()
        self.assertEqual(HelpRequest.objects.count(), 2)

    def test_from_goals_and_one_open_without_a_trip(self):
        goal = BucketListItem.objects.create(user=self.mem, custom_title="See the fjords")
        self.send(trip="", goals=[goal.pk])
        self.send(trip="", goals=[goal.pk])
        request = HelpRequest.objects.get()
        self.assertEqual(list(request.goals.all()), [goal])
        self.assertContains(self.page(request, self.agent_user), "See the fjords")
        self.client.force_login(self.mem)
        self.client.post(reverse("agent_desk:link_trip", args=[request.pk]), {"trip": self.trip.pk})
        request.refresh_from_db()
        self.assertEqual((request.trip, request.awaits_trip), (self.trip, False))

    def test_someone_elses_goals_cannot_be_used(self):
        goal = BucketListItem.objects.create(user=self.other, custom_title="Theirs")
        self.send(trip="", goals=[goal.pk])
        self.assertFalse(HelpRequest.objects.exists())

    def test_what_stops_a_request(self):
        for changes in (
            {"home_state": "CA"},
            {"what_help": ""},
            {"contact": ""},
            {"is_adult": None},
            {"accepts_notice": None},
            {"trip": ""},
        ):
            with self.subTest(changes):
                self.send(**changes)
                self.assertFalse(HelpRequest.objects.exists())
        self.mem.date_of_birth = date(timezone.localdate().year - 16, 1, 1)
        self.mem.save()
        self.assertContains(self.send(), "18 or older")
        self.assertFalse(HelpRequest.objects.exists())

    def test_the_monthly_limit_pauses_and_says_when(self):
        self.change(monthly_limit=1)
        request = self.sent()
        self.act(request, self.mem, "withdraw")
        response = self.send(self.other, trip=self.make_trip(self.other).pk)
        self.assertContains(response, "Try again from")
        self.assertEqual(HelpRequest.objects.count(), 1)
        HelpRequest.objects.update(created_at=timezone.now() - timedelta(days=31))
        self.send(self.other, trip=Trip.objects.get(created_by=self.other).pk)
        self.assertEqual(HelpRequest.objects.count(), 2)

    def test_away_pauses_new_requests_and_open_ones_keep_working(self):
        request = self.sent()
        self.client.force_login(self.agent_user)
        self.client.post(reverse("agent_desk:desk"), {"is_away": "on"})
        response = self.send(self.other, trip=self.make_trip(self.other).pk)
        self.assertContains(response, "is away")
        self.assertEqual(HelpRequest.objects.count(), 1)
        self.say(request, self.agent_user)
        self.say(request, self.mem)
        self.assertEqual(Message.objects.count(), 2)


class DeskTests(RequestFixture):
    def test_the_vendors_group_opens_nothing(self):
        request = self.sent()
        self.other.groups.add(Group.objects.get_or_create(name="Vendors")[0])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("agent_desk:desk")).status_code, 404)
        self.assertEqual(self.page(request, self.other).status_code, 404)

    def test_a_switched_off_profile_opens_no_desk(self):
        self.change(is_active=False)
        self.client.force_login(self.agent_user)
        self.assertEqual(self.client.get(reverse("agent_desk:desk")).status_code, 404)

    def test_the_agent_sees_their_list(self):
        self.sent()
        self.client.force_login(self.agent_user)
        self.assertContains(self.client.get(reverse("agent_desk:desk")), "Morgan")


class PilotTests(RequestFixture):
    def setUp(self):
        super().setUp()
        self.change(is_active=False)
        self.profile.pilot_members.add(self.mem)

    def test_pilot_members_see_the_page_and_can_ask(self):
        self.client.force_login(self.mem)
        self.assertContains(self.client.get(self.url), reverse("agent_desk:ask"))
        self.send()
        self.assertEqual(HelpRequest.objects.count(), 1)
        self.client.force_login(self.agent_user)
        self.assertEqual(self.client.get(reverse("agent_desk:desk")).status_code, 200)

    def test_others_see_nothing(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get(reverse("agent_desk:ask")).status_code, 404)


class StageTests(RequestFixture):
    def stage(self, request):
        request.refresh_from_db()
        return request.stage

    def test_each_change_is_for_the_right_person(self):
        request = self.sent()
        for action, extra in (("working", {}), ("booked", {"kind": "flights"}), ("close", {"reason": "declined"})):
            for user in (self.mem, self.staff):
                self.assertEqual(self.act(request, user, action, **extra).status_code, 403, action)
        self.assertEqual(self.act(request, self.agent_user, "withdraw").status_code, 403)
        self.assertEqual(self.stage(request), Stage.NEW)
        self.act(request, self.agent_user, "working")
        self.assertEqual(self.stage(request), Stage.WORKING)
        self.say(request, self.agent_user, price="1200")
        self.assertEqual(self.stage(request), Stage.QUOTED)
        self.act(request, self.agent_user, "booked", kind="both")
        self.assertEqual((self.stage(request), request.booked_kind), (Stage.BOOKED, "both"))
        self.act(request, self.agent_user, "close", reason="declined")
        self.assertEqual(self.stage(request), Stage.BOOKED)
        self.act(request, self.mem, "withdraw")
        self.assertEqual((self.stage(request), request.close_reason), (Stage.CLOSED, "withdrawn"))

    def test_a_closed_request_stays_closed(self):
        request = self.sent()
        self.act(request, self.agent_user, "close", reason="no_reply")
        for user, action, extra in (
            (self.agent_user, "working", {}),
            (self.agent_user, "booked", {"kind": "flights"}),
            (self.mem, "withdraw", {}),
        ):
            self.act(request, user, action, **extra)
        self.say(request, self.agent_user, price="5")
        self.say(request, self.mem)
        self.assertEqual((self.stage(request), request.close_reason), (Stage.CLOSED, "no_reply"))
        self.assertFalse(Message.objects.exists())

    def test_a_member_cannot_send_a_quote(self):
        request = self.sent()
        self.say(request, self.mem, price="1", attachment=SimpleUploadedFile("q.pdf", PDF))
        message = Message.objects.get()
        self.assertFalse(message.is_quote)

    def test_only_a_pdf_can_be_attached(self):
        request = self.sent()
        response = self.say(request, self.agent_user, attachment=SimpleUploadedFile("q.pdf", b"<html>"))
        self.assertContains(response, "only a PDF")
        self.assertFalse(Message.objects.exists())

    def test_switching_the_agent_off_closes_and_tells(self):
        request = self.sent()
        boss = User.objects.create_superuser("root", "root@example.com", "pw-1234-abcd")
        self.client.force_login(boss)
        data = {
            "vendor": self.vendor.pk,
            "user": self.agent_user.pk,
            "states_served": ["PA", "OH"],
            "how_paid": "x",
            "monthly_limit": 20,
        }
        response = self.client.post(reverse("admin:agent_desk_agentprofile_change", args=[self.profile.pk]), data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual((self.stage(request), request.close_reason), (Stage.CLOSED, "unavailable"))
        self.assertTrue(Notification.objects.filter(user=self.mem, title__contains="no longer available").exists())
        self.assertEqual(self.page(request, self.mem).status_code, 200)


def eastern(day, hour=10):
    return datetime(2026, 12, day, hour, tzinfo=services.BUSINESS_ZONE)


class OverdueTests(RequestFixture):
    def alerts(self):
        return Notification.objects.filter(user=self.staff, notification_type__name="agent_overdue").count()

    def test_weekends_are_skipped(self):
        # 4 December 2026 is a Friday.
        self.assertEqual(services.reply_due(eastern(4)), eastern(8))
        self.assertEqual(services.reply_due(eastern(5)), eastern(9, 0))
        self.assertEqual(services.reply_due(eastern(7)), eastern(9))

    def test_the_alert_fires_once_and_stops_after_a_reply(self):
        request = self.sent()
        HelpRequest.objects.update(waiting_since=eastern(4))
        self.assertEqual(services.alert_overdue(eastern(8, 9)), 0)
        self.assertEqual(services.alert_overdue(eastern(8, 11)), 1)
        self.assertEqual(services.alert_overdue(eastern(9)), 0)
        self.assertEqual(self.alerts(), 1)
        self.say(request, self.agent_user)
        self.assertEqual(services.alert_overdue(eastern(28)), 0)
        self.assertEqual(self.alerts(), 1)

    def test_the_dashboard_lists_it(self):
        self.sent()
        HelpRequest.objects.update(waiting_since=timezone.now() - timedelta(days=10))
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse("pages:staff_dashboard")), "Travel agent replies overdue")


class EmailTests(RequestFixture):
    def test_email_carries_no_message_price_or_trip(self):
        request = self.sent()
        self.say(request, self.agent_user, body="Hush words", price="4321", attachment=SimpleUploadedFile("z.pdf", PDF))
        self.say(request, self.mem, body="Quiet words")
        self.act(request, self.agent_user, "booked", kind="flights")
        self.act(request, self.mem, "withdraw")
        HelpRequest.objects.update(stage=Stage.NEW, waiting_since=eastern(4))
        services.alert_overdue(eastern(28))
        services.agent_left(self.profile)
        self.assertGreaterEqual(len(mail.outbox), 6)
        for sent in mail.outbox:
            text = f"{sent.subject}\n{sent.body}"
            for private in ("Hush", "Quiet", "4321", "Lisbon", "Flights please", "Text me", "z.pdf"):
                self.assertNotIn(private, text)


class RetentionTests(RequestFixture):
    def make(self, owner, **fields):
        trip = fields.pop("trip", None)
        request = HelpRequest.objects.create(
            agent=self.profile,
            member=owner,
            trip=trip,
            home_state="PA",
            what_help="x",
            contact="y",
            notice_version="1",
            notice_accepted_at=timezone.now(),
        )
        HelpRequest.objects.filter(pk=request.pk).update(**fields)
        return request

    def test_old_requests_and_files_go_and_nothing_else(self):
        now = timezone.now()
        old, recent = now - timedelta(days=400), now - timedelta(days=100)
        gone = self.make(member("a"), stage=Stage.CLOSED, closed_at=old)
        long_ago = self.make_trip(self.mem, "Over", end_in=-400)
        booked_gone = self.make(self.mem, stage=Stage.CLOSED, closed_at=old, booked_at=old, trip=long_ago)
        kept = [
            self.make(member("b"), stage=Stage.CLOSED, closed_at=recent),
            # Closed long ago, but the trip it booked was recent.
            self.make(member("c"), stage=Stage.CLOSED, closed_at=old, booked_at=old, trip=self.trip),
            # Old but still open.
            self.make(member("d")),
        ]
        files = []
        for request in (gone, kept[0]):
            message = Message.objects.create(request=request, body="m", attachment=SimpleUploadedFile("q.pdf", PDF))
            files.append(message.attachment)
        with self.captureOnCommitCallbacks(execute=True):
            call_command("agent_desk_jobs", stdout=mock.Mock())
        self.assertEqual(set(HelpRequest.objects.all()), set(kept))
        self.assertNotIn(booked_gone, HelpRequest.objects.all())
        self.assertFalse(files[0].storage.exists(files[0].name))
        self.assertTrue(files[1].storage.exists(files[1].name))
        self.assertEqual(Message.objects.count(), 1)
        self.assertTrue(Trip.objects.filter(pk=long_ago.pk).exists())

    def test_a_booking_closes_itself_14_days_after_the_trip(self):
        request = self.make(self.mem, stage=Stage.BOOKED, booked_at=timezone.now(), trip=self.trip)
        self.assertEqual(services.close_finished(self.trip.end_date + timedelta(days=14)), 0)
        self.assertEqual(services.close_finished(self.trip.end_date + timedelta(days=15)), 1)
        request.refresh_from_db()
        self.assertEqual((request.stage, request.close_reason), (Stage.CLOSED, "finished"))
