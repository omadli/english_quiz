from django.apps import AppConfig


class MywordsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.mywords"
    label = "mywords"
    verbose_name = "My Words"
