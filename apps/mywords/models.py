from django.conf import settings
from django.db import models

from apps.common.models import TimeStampedModel


class UserText(TimeStampedModel):
    """A text the learner pasted to mine for unknown words.

    Deliberately outside the daily delivery/exam pipeline: personal material
    lives in its own section so the curriculum cursor and SRS stay untouched.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="texts"
    )
    title = models.CharField(max_length=80)
    content = models.TextField()

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return self.title


class UserWord(TimeStampedModel):
    """One entry in the learner's personal dictionary.

    `uz` left blank means the translation is still pending (the word wasn't in
    the catalog and the learner hasn't typed one yet). `catalog_word` links the
    matching catalog row when there is one, so its image/audio can be reused.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="my_words"
    )
    en = models.CharField(max_length=100)
    uz = models.CharField(max_length=255, blank=True)
    part_of_speech = models.CharField(max_length=20, blank=True)
    definition = models.TextField(blank=True)
    example = models.TextField(blank=True)
    catalog_word = models.ForeignKey(
        "catalog.Word", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    source_text = models.ForeignKey(
        UserText, on_delete=models.SET_NULL, null=True, blank=True, related_name="words"
    )

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(fields=["user", "en"], name="uniq_user_myword_en"),
        ]

    def __str__(self):
        return f"{self.en} — {self.uz or '…'}"
