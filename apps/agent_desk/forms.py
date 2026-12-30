from django import forms
from django.utils import timezone

from apps.bucketlists.models import BucketListItem
from apps.core.uploads import check_pdf, check_size
from apps.core.widgets import DateInput
from apps.trips.models import Trip

from .models import HelpRequest, Message

MAX_PDF_MB = 10
ADULT_AGE = 18
NO_DOCUMENTS = "Don't send passport details, birth dates or card numbers here."


def _style(form):
    for field in form.fields.values():
        if not isinstance(field.widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple)):
            field.widget.attrs.setdefault("class", "sbl-input")


def askable_trips(member):
    """Trips ``member`` made, not over, with no open request."""
    taken = HelpRequest.objects.exclude(stage=HelpRequest.Stage.CLOSED).exclude(trip=None).values("trip_id")
    return Trip.objects.filter(created_by=member, deleted_at=None, end_date__gte=timezone.localdate()).exclude(
        pk__in=taken
    )


class GoalsField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, goal):
        return goal.title


class RequestForm(forms.ModelForm):
    goals = GoalsField(
        queryset=BucketListItem.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "shrink-0"}),
        label="Or choose bucket-list goals",
    )
    is_adult = forms.BooleanField(label="I'm 18 or older")
    accepts_notice = forms.BooleanField(label="I've read this and want to send my request")

    class Meta:
        model = HelpRequest
        fields = [
            "trip",
            "what_help",
            "contact",
            "home_state",
            "date_from",
            "date_to",
            "flexibility",
            "adults",
            "children",
            "departure_city",
            "budget",
        ]
        widgets = {"date_from": DateInput, "date_to": DateInput, "what_help": forms.Textarea(attrs={"rows": 5})}
        help_texts = {
            "what_help": NO_DOCUMENTS,
            "contact": "A phone number, email address or how you like to be contacted.",
        }

    def __init__(self, *args, member, agent, **kwargs):
        super().__init__(*args, **kwargs)
        self.member, self.agent = member, agent
        self.fields["trip"].queryset = askable_trips(member)
        self.fields["trip"].label = "Which trip?"
        self.fields["trip"].empty_label = "No trip yet: use bucket-list goals"
        self.fields["goals"].queryset = (
            BucketListItem.objects.filter(user=member)
            .select_related("activity", "city", "event")
            .prefetch_related("pois")
            .order_by("-created_at")
        )
        _style(self)

    def clean_home_state(self):
        state = self.cleaned_data["home_state"]
        if state not in self.agent.states_served:
            raise forms.ValidationError(f"{self.agent.vendor.name} can't help people in this state.")
        return state

    def clean(self):
        data = super().clean()
        if "trip" in data and bool(data["trip"]) == bool(data.get("goals")):
            raise forms.ValidationError("Choose either a trip or some bucket-list goals.")
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and end < start:
            self.add_error("date_to", "This is before the earliest date.")
        age = self.member.age
        if age is not None and age < ADULT_AGE:
            raise forms.ValidationError("You need to be 18 or older to ask for help.")
        return data


class MessageForm(forms.ModelForm):
    class Meta:
        model = Message
        fields = ["body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 4})}
        help_texts = {"body": NO_DOCUMENTS}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class AgentMessageForm(MessageForm):
    """The agent's reply; filling in any of the last three makes it a quote."""

    class Meta(MessageForm.Meta):
        fields = ["body", "price", "expires_on", "attachment"]
        widgets = {**MessageForm.Meta.widgets, "expires_on": DateInput, "attachment": forms.FileInput}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["attachment"].widget.attrs.update(accept="application/pdf", **{"class": "sbl-input min-h-11"})

    def clean_price(self):
        price = self.cleaned_data["price"]
        if price is not None and price < 0:
            raise forms.ValidationError("A price can't be negative.")
        return price

    def clean_expires_on(self):
        day = self.cleaned_data["expires_on"]
        if day and day < timezone.localdate():
            raise forms.ValidationError("This date has passed.")
        return day

    def clean_attachment(self):
        return check_pdf(check_size(self.cleaned_data["attachment"], MAX_PDF_MB))


class StaffOpenForm(forms.Form):
    reason = forms.CharField(
        label="Why are you opening it?", max_length=300, help_text="Only for a complaint or a support issue."
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)


class AwayForm(forms.Form):
    is_away = forms.BooleanField(required=False, label="I'm away: pause new requests")
    back_on = forms.DateField(required=False, label="Back on", widget=DateInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _style(self)
