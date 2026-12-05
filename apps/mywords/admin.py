from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import UserText, UserWord


@admin.register(UserWord)
class UserWordAdmin(ModelAdmin):
    list_display = ("en", "uz", "user", "catalog_word", "source_text", "created_at")
    search_fields = ("en", "uz")
    raw_id_fields = ("user", "catalog_word", "source_text")


@admin.register(UserText)
class UserTextAdmin(ModelAdmin):
    list_display = ("title", "user", "created_at")
    search_fields = ("title",)
    raw_id_fields = ("user",)
