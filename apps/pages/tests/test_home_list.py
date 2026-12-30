"""The list on the signed-out home page (docs/plans/homepage-upgrade.md H2): which items staff have picked, and
ticking them with and without JavaScript."""

from datetime import date, timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from apps.approval_system.models import ApprovalStatus
from apps.bucketlists import shortlist
from apps.bucketlists.tests.test_bucketlists import BucketFixture
from apps.locations.models import POI

FETCH = {"X-Requested-With": "fetch"}


def add_url(kind, obj):
    return reverse("bucketlists:shortlist_add", args=[kind, obj.pk])


def remove_url(kind, obj):
    return reverse("bucketlists:shortlist_remove", args=[kind, obj.pk])


def feature(obj, order):
    type(obj).objects.filter(pk=obj.pk).update(is_featured=True, featured_order=order)


class HomeListFixture(BucketFixture):
    def setUp(self):
        super().setUp()
        self.client.logout()
        cache.clear()

    def pick_all(self):
        for order, obj in enumerate((self.event, self.poi, self.city, self.activity), start=1):
            feature(obj, order)

    def names(self):
        return [pick["name"] for pick in self.client.get(reverse("pages:home")).context["picks"]]

    def make_poi(self, name, **extra):
        values = {"city": self.city, "latitude": 1, "longitude": 2, "approval_status": ApprovalStatus.APPROVED}
        return POI.objects.create(name=name, slug=name.lower().replace(" ", "-"), **{**values, **extra})


class PickTests(HomeListFixture):
    def test_highest_featured_order_first_with_where_each_is(self):
        self.pick_all()
        picks = self.client.get(reverse("pages:home")).context["picks"]
        self.assertEqual([p["name"] for p in picks], ["Ridge Walk", "Testville", "Old Bridge", "Jazz Night"])
        self.assertEqual(picks[2]["where"], "Testville, Testland")
        self.assertEqual(picks[1]["where"], "Testland")

    def test_featured_without_an_order_is_not_picked(self):
        self.pick_all()
        feature(self.make_poi("Imported Park"), 0)
        self.assertNotIn("Imported Park", self.names())

    def test_unapproved_and_past_items_are_left_out(self):
        self.pick_all()
        feature(self.make_poi("Draft Place", approval_status=ApprovalStatus.PENDING), 50)
        type(self.event).objects.filter(pk=self.event.pk).update(
            start_date=date.today() - timedelta(days=3), end_date=date.today() - timedelta(days=2)
        )
        self.assertEqual(self.names(), ["Ridge Walk", "Testville", "Old Bridge"])

    def test_six_at_most(self):
        self.pick_all()
        for number in range(5):
            feature(self.make_poi(f"Spot {number}"), 100 + number)
        self.assertEqual(len(self.names()), 6)

    def test_fewer_than_three_leaves_just_the_browse_links(self):
        feature(self.city, 1)
        feature(self.poi, 2)
        page = self.client.get(reverse("pages:home"))
        self.assertEqual(page.context["picks"], [])
        self.assertNotContains(page, "What have you always wanted to do?")
        self.assertContains(page, "Browse places, activities and events")
        self.assertContains(page, reverse("events:event_list"))


class TickTests(HomeListFixture):
    def setUp(self):
        super().setUp()
        self.pick_all()

    def test_without_javascript_ticking_comes_back_to_the_list(self):
        back = reverse("pages:home") + "#list"
        response = self.client.post(add_url("city", self.city), {"next": back})
        self.assertRedirects(response, back, fetch_redirect_response=False)
        page = self.client.get(reverse("pages:home"))
        self.assertContains(page, f'action="{remove_url("city", self.city)}"')
        response = self.client.post(remove_url("city", self.city), {"next": back})
        self.assertRedirects(response, back, fetch_redirect_response=False)
        self.assertEqual(self.client.session.get(shortlist.SESSION_KEY), None)

    def test_removing_from_the_list_page_stays_there(self):
        self.client.post(add_url("city", self.city))
        response = self.client.post(remove_url("city", self.city))
        self.assertRedirects(response, reverse("bucketlists:shortlist"))

    def test_fetch_answers_with_the_list_and_leaves_no_message(self):
        response = self.client.post(add_url("city", self.city), headers=FETCH)
        self.assertEqual(response.json(), {"count": 1, "names": ["Testville"], "more": 0})
        response = self.client.post(add_url("poi", self.poi), headers=FETCH)
        self.assertEqual(response.json()["names"], ["Testville", "Old Bridge"])
        response = self.client.post(remove_url("city", self.city), headers=FETCH)
        self.assertEqual(response.json(), {"count": 1, "names": ["Old Bridge"], "more": 0})
        self.assertNotContains(self.client.get(reverse("pages:home")), "to your list.")

    def test_a_long_list_names_the_newest_six(self):
        for number in range(7):
            response = self.client.post(add_url("poi", self.make_poi(f"Spot {number}")), headers=FETCH)
        self.assertEqual(response.json()["names"], [f"Spot {n}" for n in range(1, 7)])
        self.assertEqual((response.json()["count"], response.json()["more"]), (7, 1))

    def test_a_full_list_says_so(self):
        self.client.post(add_url("city", self.city))
        with patch("apps.bucketlists.shortlist.MAX_ITEMS", 1):
            response = self.client.post(add_url("poi", self.poi), headers=FETCH)
            self.assertEqual((response.status_code, response.json()["message"]), (409, shortlist.FULL_MESSAGE))
            back = reverse("pages:home") + "#list"
            self.client.post(add_url("poi", self.poi), {"next": back})
            self.assertContains(self.client.get(reverse("pages:home")), shortlist.FULL_MESSAGE)

    @override_settings(SIGNUP_MODE="open")
    def test_keeping_the_list_when_sign_up_is_open(self):
        self.assertContains(self.client.get(reverse("pages:home")), "Create an account to keep it")

    @override_settings(SIGNUP_MODE="invite")
    def test_keeping_the_list_by_invitation(self):
        page = self.client.get(reverse("pages:home"))
        self.assertContains(page, "Log in to keep it")
        self.assertNotContains(page, "Create an account")

    def test_query_count_with_an_empty_list(self):
        self.client.get(reverse("pages:home"))  # fills the catalogue counts cache
        with self.assertNumQueries(4):
            self.client.get(reverse("pages:home"))


class BrowseLinkTests(HomeListFixture):
    def test_a_visitor_following_places_gets_the_public_list(self):
        self.make_poi("Unseen Draft", approval_status=ApprovalStatus.PENDING)
        response = self.client.get(reverse("locations:dashboard"), follow=True)
        self.assertRedirects(response, reverse("locations:poi_list"))
        self.assertContains(response, "Old Bridge")
        self.assertNotContains(response, "Unseen Draft")

    def test_a_member_still_gets_the_places_dashboard(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("locations:dashboard"))
        self.assertTemplateUsed(response, "locations/dashboard.html")
