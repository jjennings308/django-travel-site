"""The section editor shows a travel section's legs, and offers to turn a logistics table's
"A → B" rows into legs (docs/plans/trip-items-and-confirmations.md, Phase D)."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.trips.models import Day, Section, TransportLeg, Trip, TripGrant, TripRole

User = get_user_model()


class SectionEditorTests(TestCase):
    def setUp(self):
        self.editor = User.objects.create_user("ed", "ed@example.com", "pw-1234-abcd")
        self.trip = Trip.objects.create(
            name="Europe", start_date=date(2027, 9, 20), end_date=date(2027, 9, 21), created_by=self.editor
        )
        TripGrant.objects.create(trip=self.trip, user=self.editor, role=TripRole.EDITOR)
        self.day = Day.objects.create(trip=self.trip, day_number=1, date=date(2027, 9, 20))
        self.client.force_login(self.editor)

    def test_travel_section_lists_its_legs_with_edit_links(self):
        section = Section.objects.create(day=self.day, section_type="travel", title="Train south", content={})
        leg = TransportLeg.objects.create(
            trip=self.trip, date=self.day.date, origin="Butzbach", destination="Frankfurt Hbf", section=section
        )
        url = reverse("trips:section_edit", args=[self.trip.pk, self.day.pk, section.pk])
        page = self.client.get(url)
        self.assertContains(page, "Legs shown here")
        self.assertContains(page, reverse("trips:leg_edit", args=[self.trip.pk, leg.pk]) + "?next=" + url)
        self.assertContains(page, reverse("trips:leg_quick_add", args=[self.trip.pk, self.day.pk]))
        added = self.client.post(
            reverse("trips:leg_quick_add", args=[self.trip.pk, self.day.pk]),
            {
                "origin": "Frankfurt Hbf",
                "destination": "Augsburg Hbf",
                "mode": "train",
                "est_duration": "2.5 hrs",
                "section": section.pk,
                "next": url,
            },
        )
        self.assertRedirects(added, url, fetch_redirect_response=False)  # back to the section page
        self.assertEqual(section.legs.count(), 2)

    def test_logistics_table_with_arrow_rows_offers_turn_into_legs(self):
        section = Section.objects.create(
            day=self.day,
            section_type="logistics_table",
            title="Trains",
            content={"columns": ["Leg", "Time"], "rows": [["Butzbach → Frankfurt Hbf", "~45 min"]]},
        )
        page = self.client.get(reverse("trips:section_edit", args=[self.trip.pk, self.day.pk, section.pk]))
        self.assertContains(page, reverse("trips:section_to_legs", args=[self.trip.pk, self.day.pk, section.pk]))
