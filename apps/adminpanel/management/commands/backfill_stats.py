import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.adminpanel.services.rollup import rollup_day


class Command(BaseCommand):
    help = "Rebuild DailyStat rows for the last N days (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30)

    def handle(self, *args, **options):
        today = timezone.localdate()
        for i in range(options["days"], 0, -1):
            day = today - datetime.timedelta(days=i)
            rollup_day(day)
        self.stdout.write(self.style.SUCCESS(f"backfilled {options['days']} days"))
