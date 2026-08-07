from celery import shared_task

from apps.adminpanel.services.rollup import rollup_day, yesterday


@shared_task
def rollup_daily_stats() -> None:
    rollup_day(yesterday())
