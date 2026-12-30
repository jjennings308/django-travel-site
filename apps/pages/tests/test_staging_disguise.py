"""The disguise applied to staging's copy of production (site roadmap R16; scripts/staging_disguise.sql).
In pages because it touches accounts and trips tables."""

from datetime import date
from pathlib import Path

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase

from apps.agent_desk.models import AgentProfile, HelpRequest, Message
from apps.locations.models import City, Country
from apps.vendors.models import Vendor, VendorType

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
User = get_user_model()


class DisguiseTests(TestCase):
    def test_no_real_email_phone_or_document_number_survives(self):
        from apps.trips.models import Contact, Traveler, Trip, TripInvite

        ada = User.objects.create_user("ada", "ada@real.example", "pw-1234-abcd", phone_number="+1 555 0100")
        traveler = Traveler.objects.get(user=ada)
        Traveler.objects.filter(pk=traveler.pk).update(
            passport_number="X1234567", known_traveler_number="KTN1", redress_number="R1"
        )
        trip = Trip.objects.create(name="Rome", start_date=date(2027, 5, 1), end_date=date(2027, 5, 2))
        Contact.objects.create(trip=trip, name="Hotel", email="desk@hotel.example", phone="+39 06 1")
        Contact.objects.create(trip=trip, name="Travel Co", role="Travel agent", phone="+1 555 0199")
        TripInvite.objects.create(trip=trip, email="friend@real.example")
        country = Country.objects.create(name="Testland", slug="testland", iso_code="TL", iso3_code="TLD")
        city = City.objects.create(name="Testville", slug="testville", country=country, latitude=1, longitude=2)
        agent = AgentProfile.objects.create(
            vendor=Vendor.objects.create(
                name="Travel Co",
                vendor_type=VendorType.objects.get(name="Travel agent"),
                city=city,
                description="d",
                phone="+1 555 0111",
                email="agent@real.example",
            ),
            emergency_phone="+1 555 0199",
        )
        sent = HelpRequest.objects.create(
            agent=agent,
            member=ada,
            home_state="PA",
            what_help="Our anniversary",
            contact="+1 555 0142",
            notice_version="1",
            notice_accepted_at=ada.date_joined,
        )
        Message.objects.create(request=sent, author=ada, body="Private words", price=10)
        sql = (SCRIPTS / "staging_disguise.sql").read_text()
        # Run whole, without its own transaction: the DO block has semicolons inside it.
        sql = "\n".join(line for line in sql.splitlines() if line.strip() not in ("BEGIN;", "COMMIT;"))
        with connection.cursor() as cursor:
            cursor.execute(sql)
            cursor.execute("SELECT count(*) FROM users WHERE email NOT LIKE '%%@staging.invalid'")
            self.assertEqual(cursor.fetchone()[0], 0)
        ada.refresh_from_db()
        self.assertEqual((ada.email, ada.phone_number), (f"user{ada.pk}@staging.invalid", ""))
        traveler.refresh_from_db()
        self.assertEqual(
            (traveler.passport_number, traveler.known_traveler_number, traveler.redress_number), ("", "", "")
        )
        hotel = Contact.objects.get(name="Hotel")
        self.assertTrue(hotel.email.endswith("@staging.invalid"))
        self.assertEqual(hotel.phone, "+39 06 1")  # businesses' numbers stay
        self.assertEqual(Contact.objects.get(role="Travel agent").phone, "")
        self.assertTrue(TripInvite.objects.get().email.endswith("@staging.invalid"))
        sent.refresh_from_db()
        self.assertEqual((sent.what_help, sent.contact), ("Removed on staging", "Removed on staging"))
        self.assertEqual((Message.objects.get().body, Message.objects.get().price), ("Removed on staging", None))
        agent.refresh_from_db()
        self.assertEqual((agent.emergency_phone, agent.vendor.phone, agent.vendor.email), ("", "", ""))
