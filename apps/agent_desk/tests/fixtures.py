"""A booked-up trip with one of everything, made by its creator, for the trip-access tests."""

from datetime import time

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.agent_desk.models import HelpRequest
from apps.media_app.models import Media
from apps.trips import urls as trip_urls
from apps.trips.forms import CommentForm
from apps.trips.models import (
    BookingTask,
    Checklist,
    ChecklistItem,
    Confirmation,
    ConfirmationFile,
    Contact,
    Day,
    Lodging,
    Meal,
    Option,
    OptionGroup,
    Section,
    TransportLeg,
    TripActivity,
    TripExpense,
    TripGrant,
    TripIdea,
)

from .test_requests import PDF, RequestFixture

# A one-pixel PNG.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c49444154789c63f8cfc0000003010100c9fe92ef0000000049454e44ae426082"
)


class TripFixture(RequestFixture):
    def setUp(self):
        super().setUp()
        TripGrant.objects.create(trip=self.trip, user=self.mem, role="editor", granted_by=self.mem)
        start = self.trip.start_date
        self.day = Day.objects.create(trip=self.trip, day_number=1, date=start)
        self.leg = TransportLeg.objects.create(trip=self.trip, origin="A", destination="B", date=start)
        self.stay = Lodging.objects.create(trip=self.trip, name="Inn", check_in=start, check_out=self.trip.end_date)
        self.confirmation = Confirmation.objects.create(trip=self.trip, confirmation_number="THEIRS1")
        self.confirmation.link(self.leg)
        self.file = ConfirmationFile(
            confirmation=self.confirmation, original_name="t.pdf", size=1, uploaded_by=self.mem
        )
        self.file.file.save("t.pdf", SimpleUploadedFile("t.pdf", PDF))
        self.task = BookingTask.objects.create(trip=self.trip, title="Book it")

    def send_and_let_in(self):
        request = self.sent()
        self.client.force_login(self.mem)
        self.client.post(reverse("agent_desk:trip_access", args=[request.pk]))
        return HelpRequest.objects.get(pk=request.pk)

    def role(self, user=None):
        grants = TripGrant.objects.filter(trip=self.trip, user=user or self.agent_user)
        return grants.values_list("role", flat=True).first()

    def one_of_everything(self):
        """{url name: URL} for every trips URL, pointed at things the creator added."""
        trip, day = self.trip, self.day
        section = Section.objects.create(day=day, section_type=Section.Type.NOTE, title="Note", order=1, content={})
        meal = Meal.objects.create(day=day, meal_type="dinner", name="Dinner", reserved_time=time(19, 0))
        activity = TripActivity.objects.create(trip=trip, day=day, title="Tour")
        group = OptionGroup.objects.create(trip=trip, day=day, prompt="Choose")
        option = Option.objects.create(group=group, title="One")
        idea = TripIdea.objects.create(trip=trip, title="Idea", added_by=self.mem)
        checklist = Checklist.objects.create(trip=trip, title="Pack")
        tick = ChecklistItem.objects.create(checklist=checklist, text="Socks")
        contact = Contact.objects.create(trip=trip, name="Desk")
        info = trip.infos.create(title="Know")
        expense = TripExpense.objects.create(
            trip=trip, description="Lunch", amount=1, currency="USD", paid_by=trip.travelers.create(name="Ann")
        )
        trip.add_photos([SimpleUploadedFile("p.png", PNG, content_type="image/png")], self.mem)
        media = Media.objects.get()
        comment = CommentForm({"body": "Theirs"})
        comment.is_valid()
        comment = comment.save(author=self.mem, target=trip)
        values = {
            "pk": trip.pk,
            "trip_pk": trip.pk,
            "day_pk": day.pk,
            "leg_pk": self.leg.pk,
            "stay_pk": self.stay.pk,
            "confirmation_pk": self.confirmation.pk,
            "file_pk": self.file.pk,
            "task_pk": self.task.pk,
            "checklist_pk": checklist.pk,
            "item_pk": self.leg.pk,
            "change_pk": 0,
            "token": "nothing",
            "media_pk": media.pk,
            "expense_pk": expense.pk,
            "section_type": "note",
            "kind": "leg",
            "obj_pk": 0,
            "meal_pk": meal.pk,
            "activity_pk": activity.pk,
            "group_pk": group.pk,
            "idea_pk": idea.pk,
            "option_pk": option.pk,
            "contact_pk": contact.pk,
            "info_pk": info.pk,
            "note_pk": trip.pk,
        }
        # Where "pk" means something other than the trip.
        own_pk = {
            "day_edit": day.pk,
            "day_delete": day.pk,
            "section_edit": section.pk,
            "section_delete": section.pk,
            "section_to_legs": section.pk,
            "section_to_travel_notes": section.pk,
            "comment_edit": comment.pk,
        }
        own_item = {"checklist_tick": tick.pk}
        urls = {}
        for pattern in trip_urls.urlpatterns:
            kwargs = {name: values[name] for name in pattern.pattern.converters}
            if pattern.name in own_pk:
                kwargs["pk"] = own_pk[pattern.name]
            if pattern.name in own_item:
                kwargs["item_pk"] = own_item[pattern.name]
            if pattern.name == "comment_create":
                kwargs = {"kind": "trip", "pk": trip.pk}
            urls[pattern.name] = reverse(f"trips:{pattern.name}", kwargs=kwargs)
        return urls
