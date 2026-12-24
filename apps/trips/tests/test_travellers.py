"""Who a trip's editor can pick or type as a traveller (trip-settings critique 2026-12-24, F1-F3, F12)."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.core.testing import make_staff
from apps.trips.forms import TripForm
from apps.trips.models import Traveler, Trip, TripGrant, TripRole
from apps.trips.services import traveller_circle, traveller_label

User = get_user_model()


def new_trip(name):
    return Trip.objects.create(name=name, start_date=date(2026, 9, 1), end_date=date(2026, 9, 3))


class TravellerCircleTests(TestCase):
    def setUp(self):
        self.editor = User.objects.create_user("eddie", "eddie@example.com", "pw")
        self.friend = User.objects.create_user("fern", "fern@example.com", "pw")
        self.stranger = User.objects.create_user("sam", "sam@example.com", "pw")
        self.trip = new_trip("Taos")
        self.other = new_trip("Not theirs")
        TripGrant.objects.create(trip=self.trip, user=self.editor, role=TripRole.EDITOR)
        TripGrant.objects.create(trip=self.trip, user=self.friend, role=TripRole.VIEWER)
        self.outsider = Traveler.objects.create(name="Olive Outside")
        self.other.travelers.add(self.outsider)
        self.companion = Traveler.objects.create(name="Cal Companion")
        self.trip.travelers.add(self.companion)
        self.client.force_login(self.editor)

    def circle(self):
        return set(traveller_circle(self.editor, self.trip))

    def post(self, **changes):
        data = {
            "name": "Taos",
            "start_date": "2026-09-01",
            "end_date": "2026-09-03",
            "status": self.trip.status,
            "home_currency": "USD",
            "budget": self.trip.budget,
            "structure": self.trip.structure,
            "travelers": [self.companion.pk],
            "new_traveler_name": "",
        }
        data.update(changes)
        return self.client.post(reverse("trips:trip_settings", args=[self.trip.pk]), data)

    def test_the_circle_is_your_own_trips_and_their_accounts(self):
        circle = self.circle()
        self.assertIn(self.companion, circle)
        self.assertIn(self.editor.traveler, circle)
        self.assertIn(self.friend.traveler, circle)  # has access, not yet on a traveller list
        self.assertNotIn(self.outsider, circle)
        self.assertNotIn(self.stranger.traveler, circle)

    def test_someone_outside_the_circle_cannot_be_posted(self):
        response = self.post(travelers=[self.outsider.pk])
        self.assertEqual(response.status_code, 200)
        self.assertIn("travelers", response.context["form"].errors)
        self.assertEqual(list(self.trip.travelers.all()), [self.companion])

    def test_a_typed_outsider_is_a_new_person(self):
        self.assertEqual(self.post(new_traveler_name="olive outside").status_code, 302)
        added = self.trip.travelers.get(name="olive outside")
        self.assertNotEqual(added, self.outsider)

    def test_a_name_two_people_share_is_a_message_not_a_crash(self):
        twins = [Traveler.objects.create(name="Jo Twin") for _ in range(2)]
        for twin in twins:
            new_trip("Earlier").travelers.add(twin)
        for trip in Trip.objects.filter(name="Earlier"):
            TripGrant.objects.create(trip=trip, user=self.editor, role=TripRole.VIEWER)
        response = self.post(new_traveler_name="Jo Twin", name="Renamed")
        self.assertContains(response, "More than one person is called Jo Twin")
        self.assertContains(response, "Nothing was saved")
        self.trip.refresh_from_db()
        self.assertEqual(self.trip.name, "Taos")

    def test_a_shared_name_means_the_one_already_on_the_trip(self):
        here, there = Traveler.objects.create(name="Jo Twin"), Traveler.objects.create(name="Jo Twin")
        self.trip.travelers.add(here)
        earlier = new_trip("Earlier")
        earlier.travelers.add(there)
        TripGrant.objects.create(trip=earlier, user=self.editor, role=TripRole.VIEWER)
        self.assertEqual(self.post(travelers=[here.pk], new_traveler_name="Jo Twin").status_code, 302)
        self.assertEqual(Traveler.objects.filter(name="Jo Twin").count(), 2)

    def test_shared_names_are_told_apart(self):
        self.trip.travelers.add(Traveler.objects.create(name=self.friend.traveler.name))
        labels = [traveller_label(person) for person in traveller_circle(self.editor, self.trip)]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertIn("fern (fern)", labels)

    def test_staff_still_get_only_people_on_trips(self):
        boss = make_staff(User.objects.create_user("boss", "boss@example.com", "pw", is_staff=True))
        form = TripForm(instance=self.trip, user=boss)
        offered = set(form.fields["travelers"].queryset)
        self.assertIn(self.outsider, offered)
        self.assertNotIn(self.stranger.traveler, offered)

    def test_travellers_are_tick_boxes(self):
        response = self.client.get(reverse("trips:trip_settings", args=[self.trip.pk]))
        self.assertContains(response, 'type="checkbox" name="travelers"')
