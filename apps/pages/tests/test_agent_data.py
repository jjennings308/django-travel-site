"""Travel agent requests in the data download and account deletion (travel-agent plan TA2). Here rather
than in agent_desk because account_data is in pages."""

import io
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile

from apps.agent_desk.models import HelpRequest, Message
from apps.agent_desk.tests.test_requests import PDF, RequestFixture
from apps.pages import account_data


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
