"""Delete sign-in records older than 90 days (login history, decided by James 2026-12-07; accounts.services).

Nightly from cron on production through scripts/run_job.sh. ``--dry-run`` says how many would go and deletes nothing.
"""

from django.core.management.base import BaseCommand

from apps.accounts.services import LOGIN_HISTORY_DAYS, prune_login_history


class Command(BaseCommand):
    help = f"Delete sign-in records older than {LOGIN_HISTORY_DAYS} days."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, dry_run=False, **options):
        count = prune_login_history(dry_run=dry_run)
        self.stdout.write(
            f"{'Would delete' if dry_run else 'Deleted'} {count} sign-in record{'s' if count != 1 else ''}."
        )
