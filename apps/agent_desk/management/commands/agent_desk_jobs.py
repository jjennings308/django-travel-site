"""The travel agent desk's scheduled job: overdue alerts, closing finished bookings, deleting old requests.

Run hourly from cron; each step only acts on what is newly due, so a repeat run does nothing.
"""

from django.core.management.base import BaseCommand

from apps.agent_desk import services


class Command(BaseCommand):
    help = "Alert staff to overdue requests, close finished bookings and delete old requests."

    def handle(self, *args, **options):
        alerted, closed, deleted = services.alert_overdue(), services.close_finished(), services.delete_old()
        self.stdout.write(f"Alerted {alerted}, closed {closed}, deleted {deleted}.")
