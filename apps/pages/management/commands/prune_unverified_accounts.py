"""Delete sign-ups whose email was never verified, after 30 days (visitor-shortlist plan VS2;
pages.account_data). Their copied "Your list" goals go with them.

Daily from cron on production. A dry run unless ``--apply``. Each account is its own transaction,
so one failure doesn't stop the rest (and is reported, exit 1).
"""

from django.core.management.base import BaseCommand, CommandError

from apps.pages import account_data


class Command(BaseCommand):
    help = "Delete accounts never verified after 30 days (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, apply=False, **options):
        due = list(account_data.unverified_due())
        if not due:
            self.stdout.write("No unverified accounts to delete.")
            return
        failed = 0
        for user in due:
            if not apply:
                self.stdout.write(f"Would delete {user.username} (signed up {user.date_joined:%Y-%m-%d}).")
                continue
            try:
                self.stdout.write("Deleted " + account_data.purge_unverified(user))
            except Exception as exc:  # noqa: BLE001 - report and carry on with the others
                failed += 1
                self.stderr.write(f"Could not delete {user.username}: {exc}")
        if failed:
            raise CommandError(f"{failed} account(s) could not be deleted.")
