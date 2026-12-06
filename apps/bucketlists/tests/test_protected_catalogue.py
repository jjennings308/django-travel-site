"""Standards-alignment S5: members' bucket-list goals and reviews keep a catalogue item from being deleted, and the
delete pages say what is in the way instead of failing."""

from django.db.models import ProtectedError
from django.urls import reverse

from apps.approval_system.models import ApprovalStatus
from apps.bucketlists.models import BucketListItem
from apps.events.models import Event
from apps.events.tests.test_events import EventFixture
from apps.reviews.models import Review


class ProtectedCatalogueTests(EventFixture):
    def test_deleting_an_event_on_a_bucket_list_is_refused_with_a_reason(self):
        event = self.make("Jazz Night", status=ApprovalStatus.PENDING, created_by=self.alice)
        BucketListItem.objects.create(user=self.bob, event=event)
        self.client.force_login(self.alice)
        response = self.client.post(reverse("events:event_delete", args=[event.slug]), follow=True)
        self.assertTrue(Event.objects.filter(pk=event.pk).exists())
        self.assertContains(response, "is used by 1 bucket list item, so it can")

    def test_a_reviewed_city_cannot_be_deleted(self):
        Review.objects.create(user=self.bob, review_type="location", location=self.city, rating=5, comment="Lovely")
        with self.assertRaises(ProtectedError):
            self.city.delete()
