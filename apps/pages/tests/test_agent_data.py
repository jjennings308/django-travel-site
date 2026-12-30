"""Travel agent requests in the data download and account deletion (travel-agent plan TA2). Here rather
than in agent_desk because account_data is in pages."""

import io
import zipfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.agent_desk.models import HelpRequest, Message
from apps.agent_desk.tests.fixtures import TripFixture
from apps.agent_desk.tests.test_requests import PDF, RequestFixture
from apps.approval_system.models import ApprovalStatus
from apps.locations.models import City, Country
from apps.pages import account_data
from apps.reviews import trip_ratings
from apps.reviews.models import TripRatingPrompt
from apps.trips.models import ConfirmationFile, Trip, TripGrant
from apps.trips.services import traveller_circle


class AccountDataTests(RequestFixture):
    def test_the_download_includes_requests_messages_and_files(self):
        request = self.sent()
        self.say(request, self.agent_user, body="Here you go", attachment=SimpleUploadedFile("q.pdf", PDF))
        name = f"files/travel_agent/request-{request.pk}-quote-{Message.objects.get().pk}.pdf"
        with zipfile.ZipFile(io.BytesIO(account_data.export_zip(self.mem))) as archive:
            text = archive.read("travel_agent_requests.json").decode()
            for expected in ("Flights please", "Here you go", "Pat Planner"):
                self.assertIn(expected, text)
            self.assertEqual(archive.read(name), PDF)

    def test_deleting_the_account_removes_them(self):
        request = self.sent()
        self.say(request, self.agent_user, attachment=SimpleUploadedFile("q.pdf", PDF))
        stored = Message.objects.get().attachment
        with self.captureOnCommitCallbacks(execute=True):
            account_data.purge(self.mem)
        self.assertFalse(HelpRequest.objects.exists())
        self.assertFalse(Message.objects.exists())
        self.assertFalse(stored.storage.exists(stored.name))


class AgentOnATripTests(TripFixture):
    """The bookings role doesn't make a member's trip the agent's own (travel-agent plan TA3)."""

    def setUp(self):
        super().setUp()
        self.send_and_let_in()

    def test_their_download_leaves_the_trip_and_what_they_uploaded_to_it_out(self):
        mine = ConfirmationFile(confirmation=self.confirmation, original_name="a.pdf", uploaded_by=self.agent_user)
        mine.size = 1
        mine.file.save("a.pdf", SimpleUploadedFile("a.pdf", PDF))
        with zipfile.ZipFile(io.BytesIO(account_data.export_zip(self.agent_user))) as archive:
            self.assertNotIn("Secret Lisbon", archive.read("trips.json").decode())
            self.assertFalse([name for name in archive.namelist() if name.startswith("files/tickets/")])

    def test_a_deleted_creators_trip_is_never_handed_to_the_agent(self):
        TripGrant.objects.filter(trip=self.trip, user=self.mem).update(role="editor")
        with self.captureOnCommitCallbacks(execute=True):
            account_data.purge(self.mem)
        self.assertFalse(Trip.objects.filter(pk=self.trip.pk).exists())

    def test_no_shared_travellers_either_way(self):
        theirs = self.trip.travelers.create(name="Client Kid")
        own = self.make_trip(self.agent_user, name="Agent holiday")
        TripGrant.objects.get_or_create(trip=own, user=self.agent_user, defaults={"role": "editor"})
        mine = own.travelers.create(name="Agent Kid")
        self.assertNotIn(theirs, traveller_circle(self.agent_user))
        self.assertNotIn(mine, traveller_circle(self.mem))

    def test_no_rating_prompt(self):
        country = Country.objects.create(name="Rateland", slug="rateland", iso_code="RL", iso3_code="RLD")
        city = City.objects.create(name="Rateville", slug="rateville", country=country, latitude=1, longitude=2)
        City.objects.filter(pk=city.pk).update(approval_status=ApprovalStatus.APPROVED)
        self.trip.cities.add(city)
        yesterday = timezone.localdate() - timedelta(days=1)
        Trip.objects.filter(pk=self.trip.pk).update(start_date=yesterday, end_date=yesterday)
        trip_ratings.ask()
        asked = set(TripRatingPrompt.objects.values_list("user_id", flat=True))
        self.assertEqual(asked, {self.mem.pk})
