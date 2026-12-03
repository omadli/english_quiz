"""Seed a starter set of shadowing clips.

All transcripts except one are US-government speeches (public domain). The
video itself is never stored — the Mini App embeds YouTube's player. Timestamps
and video ids are a starting point: verify each clip plays in the app and
adjust start/end (or deactivate) from Django admin.
"""

from django.core.management.base import BaseCommand

from apps.catalog.models import ShadowClip

CLIPS = [
    {
        "title": "We choose to go to the Moon",
        "speaker": "John F. Kennedy",
        "category": ShadowClip.Category.SPEECH,
        "level": ShadowClip.Level.B1,
        "youtube_id": "aA1LOz9liag",
        "start_sec": 0,
        "end_sec": 22,
        "transcript": (
            "We choose to go to the Moon in this decade and do the other things, "
            "not because they are easy, but because they are hard."
        ),
    },
    {
        "title": "Ask not what your country can do for you",
        "speaker": "John F. Kennedy",
        "category": ShadowClip.Category.SPEECH,
        "level": ShadowClip.Level.B1,
        "youtube_id": "PzRg--jhO8g",
        "start_sec": 0,
        "end_sec": 20,
        "transcript": (
            "And so, my fellow Americans: ask not what your country can do for you — "
            "ask what you can do for your country."
        ),
    },
    {
        "title": "Tear down this wall",
        "speaker": "Ronald Reagan",
        "category": ShadowClip.Category.SPEECH,
        "level": ShadowClip.Level.B2,
        "youtube_id": "WX00QkvK-mQ",
        "start_sec": 0,
        "end_sec": 25,
        "transcript": (
            "Mr. Gorbachev, open this gate. Mr. Gorbachev, tear down this wall!"
        ),
    },
    {
        "title": "One small step",
        "speaker": "Neil Armstrong",
        "category": ShadowClip.Category.INTERVIEW,
        "level": ShadowClip.Level.A2,
        "youtube_id": "c2pvhYQnraY",
        "start_sec": 0,
        "end_sec": 20,
        "transcript": "That's one small step for man, one giant leap for mankind.",
    },
    {
        "title": "Stay hungry, stay foolish",
        "speaker": "Steve Jobs",
        "category": ShadowClip.Category.SPEECH,
        "level": ShadowClip.Level.A2,
        "youtube_id": "UF8uR6Z6KLc",
        "start_sec": 870,
        "end_sec": 885,
        "transcript": "Stay hungry. Stay foolish.",
    },
]


class Command(BaseCommand):
    help = "Seed the starter shadowing clips (idempotent)."

    def handle(self, *args, **opts):
        created = 0
        for order, clip in enumerate(CLIPS):
            _, was_created = ShadowClip.objects.update_or_create(
                youtube_id=clip["youtube_id"],
                start_sec=clip["start_sec"],
                defaults={**clip, "order": order},
            )
            created += was_created
        msg = f"shadow clips: {created} created, {len(CLIPS)} total"
        self.stdout.write(self.style.SUCCESS(msg))
