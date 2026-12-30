"""The bookings-only role on a member's trip (travel-agent plan TA3)."""

from datetime import timedelta
from types import SimpleNamespace

from django.contrib.admin.sites import AdminSite
from django.db import transaction
from django.urls import reverse

from apps.agent_desk import services
from apps.agent_desk.admin import AgentProfileAdmin
from apps.agent_desk.models import AgentProfile
from apps.trips import changes, people
from apps.trips.models import Confirmation, Contact, Lodging, TransportLeg, TripGrant, TripInvite

from .fixtures import TripFixture

# The agent's answer to (GET, POST with no data) on every trip URL. A new URL has to be added here.
# 405: POST only. POST 302/200 is something the role may do, or a form sent back.
NO, POST_ONLY_NO, POST_ONLY_OK, YES = (403, 403), (405, 403), (405, 302), (200, 200)
EXPECTED = {
    # the agent's own pages, nothing of the member's
    "trip_list": YES,
    "traveler_profile": YES,
    "trip_create": YES,
    # reading the trip
    "trip_detail": YES,
    "trip_bookings": YES,
    "trip_todo": YES,
    "trip_history": YES,
    "trip_photos": YES,
    "trip_map": YES,
    "trip_map_data": YES,
    "trip_pdf": YES,
    "confirmation_file": YES,
    "day_fragment": YES,
    "to_book_fragment": YES,
    "item_panel": YES,
    "trip_budget": (200, 403),
    "trip_people": (200, 403),  # names only
    "trip_calendar": YES,  # the feed checks access on every fetch
    "trip_calendar_reset": POST_ONLY_OK,
    "trip_calendar_feed": (404, 404),
    "invite_accept": (404, 404),
    # comment
    "comment_create": (200, 200),
    "checklist_tick": POST_ONLY_OK,
    "idea_add": POST_ONLY_OK,
    "idea_vote": POST_ONLY_OK,
    "option_vote": POST_ONLY_OK,
    # bookings
    "stay_new": YES,
    "leg_quick_add": POST_ONLY_OK,
    "confirmation_new": YES,
    "confirmation_file_add": POST_ONLY_OK,
    "item_confirmations": YES,
    "confirmation_spread": (302, 302),
    "task_done": POST_ONLY_OK,
    "task_offer": (302, 302),
    "quick_add": POST_ONLY_NO,  # without a kind it isn't a journey or a stay
    # the creator's items
    "leg_edit": NO,
    "leg_delete": NO,
    "stay_edit": NO,
    "stay_delete": NO,
    "confirmation_edit": NO,
    "confirmation_delete": NO,
    "confirmation_file_delete": POST_ONLY_NO,
    "comment_edit": NO,
    "trip_photo_delete": POST_ONLY_NO,
    "trip_photo_cover": POST_ONLY_NO,
    "trip_photo_booklet": POST_ONLY_NO,
    # days, dates, settings, sharing, everything else an editor does
    "trip_edit": NO,
    "trip_settings": NO,
    "trip_days_fit": NO,
    "trip_shift": NO,
    "trip_extend": NO,
    "trip_reorder": NO,
    "trip_route": NO,
    "trip_delete": NO,
    "trip_share": POST_ONLY_NO,
    "trip_unshare": POST_ONLY_NO,
    "trip_restore": (302, 404),
    "trip_notify": POST_ONLY_NO,
    "trip_rates": POST_ONLY_NO,
    "trip_tidy": NO,
    "trip_travel_review": NO,
    "change_undo": POST_ONLY_NO,
    "checklist_new": NO,
    "checklist_from_template": POST_ONLY_NO,
    "checklist_edit": NO,
    "checklist_delete": POST_ONLY_NO,
    "expense_edit": NO,
    "day_create": NO,
    "day_edit": NO,
    "day_delete": NO,
    "day_add_travel": POST_ONLY_NO,
    "catalogue_link": POST_ONLY_NO,
    "section_create": NO,
    "section_edit": NO,
    "section_delete": NO,
    "section_to_legs": NO,
    "section_to_travel_notes": POST_ONLY_NO,
    "task_new": NO,
    "task_edit": NO,
    "task_delete": NO,
    "task_link": POST_ONLY_NO,
    "item_links": NO,
    "item_no_booking": POST_ONLY_NO,
    "contact_new": NO,
    "contact_edit": NO,
    "contact_delete": NO,
    "info_new": NO,
    "info_edit": NO,
    "info_delete": NO,
    "group_new": NO,
    "group_edit": NO,
    "group_delete": NO,
    "group_reopen": POST_ONLY_NO,
    "group_split": NO,
    "idea_edit": NO,
    "idea_delete": POST_ONLY_NO,
    "idea_place": POST_ONLY_NO,
    "idea_option": POST_ONLY_NO,
    "idea_from_catalogue": (404, 404),
    "option_pick": POST_ONLY_NO,
    "meal_edit": NO,
    "meal_delete": NO,
    "activity_new": NO,
    "activity_edit": NO,
    "activity_delete": NO,
    "activity_use_fee": POST_ONLY_NO,
    "trip_note_hide": POST_ONLY_NO,
}


class EveryUrlTests(TripFixture):
    def test_every_trip_url_has_an_expected_answer(self):
        self.send_and_let_in()
        urls = self.one_of_everything()
        self.assertEqual(set(urls), set(EXPECTED))
        self.client.force_login(self.agent_user)
        for name, url in urls.items():
            with self.subTest(name):
                answers = []
                for method in (self.client.get, self.client.post):
                    with transaction.atomic():
                        answers.append(method(url).status_code)
                        transaction.set_rollback(True)
                self.assertEqual(tuple(answers), EXPECTED[name])


class OwnAndOthersTests(TripFixture):
    def setUp(self):
        super().setUp()
        self.send_and_let_in()
        self.client.force_login(self.agent_user)

    def trip_url(self, name, *args):
        return reverse(f"trips:{name}", args=[self.trip.pk, *args])

    def test_others_bookings_cannot_be_changed_by_posting(self):
        for name, args, data in (
            ("leg_edit", [self.leg.pk], {"origin": "Mine", "destination": "B"}),
            ("leg_delete", [self.leg.pk], {}),
            ("stay_edit", [self.stay.pk], {"name": "Mine"}),
            ("stay_delete", [self.stay.pk], {}),
            ("confirmation_edit", [self.confirmation.pk], {"confirmation_number": "MINE"}),
            ("confirmation_delete", [self.confirmation.pk], {}),
            ("confirmation_file_delete", [self.file.pk], {}),
            ("item_confirmations", ["leg", self.leg.pk], {"action": "detach", "confirmation": self.confirmation.pk}),
        ):
            with self.subTest(name):
                self.assertEqual(self.client.post(self.trip_url(name, *args), data).status_code, 403)
        self.leg.refresh_from_db()
        self.stay.refresh_from_db()
        self.confirmation.refresh_from_db()
        self.assertEqual((self.leg.origin, self.stay.name), ("A", "Inn"))
        self.assertEqual(self.confirmation.confirmation_number, "THEIRS1")
        self.assertTrue(self.confirmation.files.filter(pk=self.file.pk).exists())
        self.assertIn(self.confirmation, self.trip.confirmations.all())
        self.assertTrue(self.leg.confirmation_links.exists())

    def test_adds_changes_and_removes_their_own(self):
        response = self.client.post(
            self.trip_url("leg_quick_add", self.day.pk), {"mode": "train", "origin": "PHL", "destination": "LIS"}
        )
        self.assertEqual(response.status_code, 302)
        leg = TransportLeg.objects.get(origin="PHL")
        self.assertEqual(leg.added_by, self.agent_user)
        stay = Lodging.objects.create(
            trip=self.trip, name="Agent hotel", check_in=self.day.date, check_out=self.trip.end_date
        )
        Lodging.objects.filter(pk=stay.pk).update(added_by=self.agent_user)
        response = self.client.post(
            self.trip_url("item_confirmations", "leg", leg.pk), {"confirmation_number": "AGENT1"}
        )
        self.assertEqual(response.status_code, 302)
        confirmation = Confirmation.objects.get(confirmation_number="AGENT1")
        self.assertEqual(confirmation.added_by, self.agent_user)
        for name, pk in (("leg_edit", leg.pk), ("stay_edit", stay.pk), ("confirmation_edit", confirmation.pk)):
            with self.subTest(name):
                self.assertEqual(self.client.get(self.trip_url(name, pk)).status_code, 200)
        for name, pk in (("confirmation_delete", confirmation.pk), ("leg_delete", leg.pk), ("stay_delete", stay.pk)):
            with self.subTest(name):
                self.assertEqual(self.client.post(self.trip_url(name, pk)).status_code, 302)
        self.assertFalse(TransportLeg.objects.filter(pk=leg.pk).exists())
        self.assertFalse(Lodging.objects.filter(pk=stay.pk).exists())

    def test_attaches_to_others_items_and_ticks_off_to_book(self):
        response = self.client.post(
            self.trip_url("item_confirmations", "stay", self.stay.pk), {"confirmation_number": "S1"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.stay.confirmation_links.exists())
        self.client.post(self.trip_url("task_done", self.task.pk), {"done": "1"})
        self.task.refresh_from_db()
        self.assertTrue(self.task.done)

    def test_pages_offer_only_what_works(self):
        page = self.client.get(self.trip_url("trip_detail"))
        self.assertContains(page, "data-agent-add")
        for url in (
            self.trip_url("leg_edit", self.leg.pk),
            self.trip_url("stay_edit", self.stay.pk),
            self.trip_url("trip_settings"),
        ):
            self.assertNotContains(page, f'href="{url}')
        self.assertNotContains(page, "data-trip-notify")

    def test_the_agent_keeps_no_offline_copy(self):
        for url in (
            self.trip_url("trip_detail"),
            self.trip_url("trip_pdf"),
            self.trip_url("confirmation_file", self.file.pk),
        ):
            with self.subTest(url):
                response = self.client.get(url)
                if response.status_code == 200:  # the booklet needs WeasyPrint's libraries
                    self.assertEqual(response.headers.get("X-SBL-No-Offline"), "1")
        self.assertNotContains(self.client.get(self.trip_url("trip_detail")), "serviceWorker.register(")
        self.client.force_login(self.mem)
        own = self.client.get(self.trip_url("trip_detail"))
        self.assertContains(own, "serviceWorker.register(")
        self.assertNotIn("X-SBL-No-Offline", own.headers)

    def test_no_change_emails(self):
        self.assertNotIn(self.agent_user, changes.recipients(self.trip))


class RoleAndGrantTests(TripFixture):
    def test_the_invite_form_never_offers_the_role(self):
        self.client.force_login(self.mem)
        url = reverse("trips:trip_people", args=[self.trip.pk])
        self.assertNotContains(self.client.get(url), 'value="agent"')
        self.client.post(url, {"action": "invite", "email": "x@example.com", "role": "agent"})
        self.assertFalse(TripInvite.objects.exists())
        self.assertNotIn("agent", [value for value, _ in people.roles_up_to("editor")])

    def test_nobody_can_be_switched_to_or_from_the_role(self):
        self.send_and_let_in()
        grant = TripGrant.objects.get(trip=self.trip, user=self.agent_user)
        self.client.force_login(self.mem)
        url = reverse("trips:trip_people", args=[self.trip.pk])
        self.client.post(url, {"action": "role", "grant": grant.pk, "role": "editor"})
        self.assertEqual(self.role(), "agent")
        friend = TripGrant.objects.create(trip=self.trip, user=self.other, role="viewer")
        self.client.post(url, {"action": "role", "grant": friend.pk, "role": "agent"})
        self.assertEqual(self.role(self.other), "viewer")

    def test_only_the_creator_lets_the_agent_in_after_confirming(self):
        request = self.sent()
        url = reverse("agent_desk:trip_access", args=[request.pk])
        self.client.force_login(self.mem)
        self.assertContains(self.client.get(url), "budget, confirmations and booking documents")
        self.assertIsNone(self.role())
        for user, status in ((self.agent_user, 403), (self.other, 404), (self.staff, 403)):
            self.client.force_login(user)
            with self.subTest(user.username):
                self.assertEqual(self.client.post(url).status_code, status)
        self.assertIsNone(self.role())

    def test_a_friends_role_is_neither_raised_nor_removed(self):
        TripGrant.objects.create(trip=self.trip, user=self.agent_user, role="viewer")
        request = self.send_and_let_in()
        self.assertEqual(self.role(), "viewer")
        services.withdraw(self.mem, request)
        self.assertEqual(self.role(), "viewer")

    def test_other_roles_are_unchanged(self):
        expected = {
            "viewer": {"view"},
            "commentor": {"view", "comment"},
            "editor": {"view", "comment", "book", "edit", "invite"},
        }
        grant = TripGrant.objects.create(trip=self.trip, user=self.other, role="viewer")
        for role, capabilities in expected.items():
            grant.role = role
            grant.save()
            with self.subTest(role):
                self.assertEqual(self.trip.capabilities_for(self.other), capabilities)


class AccessEndsTests(TripFixture):
    def check_ended(self, close):
        request = self.send_and_let_in()
        self.assertEqual(self.role(), "agent")
        close(request)
        self.assertIsNone(self.role())
        self.client.force_login(self.agent_user)
        self.assertEqual(self.client.get(reverse("trips:trip_detail", args=[self.trip.pk])).status_code, 404)

    def test_member_withdraws(self):
        self.check_ended(lambda request: services.withdraw(self.mem, request))

    def test_agent_closes(self):
        self.check_ended(lambda request: self.act(request, self.agent_user, "close", reason="declined"))

    def test_fourteen_days_after_a_booked_trip(self):
        def close(request):
            services.mark_booked(self.agent_user, request, "flights")
            services.close_finished(self.trip.end_date + timedelta(days=15))

        self.check_ended(close)

    def test_the_agent_is_switched_off(self):
        self.check_ended(lambda request: services.agent_left(request.agent))

    def test_the_request_is_deleted(self):
        self.check_ended(lambda request: request.delete())

    def test_the_creator_removes_them(self):
        def close(request):
            self.client.force_login(self.mem)
            self.client.post(reverse("agent_desk:trip_access", args=[request.pk]), {"action": "remove"})

        self.check_ended(close)

    def test_booking_adds_the_emergency_number_to_the_trip(self):
        request = self.send_and_let_in()
        self.assertFalse(Contact.objects.filter(role="Travel agent").exists())
        services.mark_booked(self.agent_user, request, "flights")
        contact = Contact.objects.get(role="Travel agent")
        self.assertEqual(contact.phone, request.agent.emergency_phone)
        self.assertIn("aren't monitored", contact.notes)


class NewLoginTests(TripFixture):
    def test_changing_the_agents_login_takes_the_old_ones_access(self):
        request = self.send_and_let_in()
        profile = request.agent
        profile.user = self.other
        form = SimpleNamespace(save_picture=lambda user: None)
        admin_class = AgentProfileAdmin(AgentProfile, AdminSite())
        admin_class.save_model(SimpleNamespace(user=self.staff), profile, form, change=True)
        self.assertIsNone(self.role())


class QuickAddTests(TripFixture):
    def test_the_agent_can_add_a_journey_or_a_stay_and_nothing_else(self):
        self.send_and_let_in()
        self.client.force_login(self.agent_user)
        url = reverse("trips:quick_add", args=[self.trip.pk, self.day.pk])
        self.client.post(url, {"kind": "travel", "text": "Train Lisbon to Porto"})
        self.client.post(url, {"kind": "stay", "text": "Hotel Aurora"})
        self.assertEqual(TransportLeg.objects.get(origin="Lisbon").added_by, self.agent_user)
        self.assertEqual(Lodging.objects.get(name="Hotel Aurora").added_by, self.agent_user)
        for data in ({"text": "Dinner"}, {"kind": "options", "text": "Where to eat"}):
            with self.subTest(data):
                self.assertEqual(self.client.post(url, data).status_code, 403)
