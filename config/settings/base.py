from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env(
    DEBUG=(bool, False),
    ALLOWED_HOSTS=(list, ["*"]),
)
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY", default="dev-insecure-change-me")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env("ALLOWED_HOSTS")

INSTALLED_APPS = [
    "unfold",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_celery_beat",
    # local
    "apps.common",
    "apps.accounts",
    "apps.catalog",
    "apps.learning",
    "apps.quiz",
    "apps.relations",
    "apps.adminpanel",
    "apps.mywords",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# Django's default is "same-origin", which strips the Referer on the YouTube
# embed request and makes the player fail with error 153 (Shadowing Pro).
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {"default": env.db("DATABASE_URL", default="sqlite:///" + str(BASE_DIR / "db.sqlite3"))}

CACHES = {"default": env.cache("REDIS_URL", default="locmemcache://")}

AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "/login/"  # passwordless web login (Faza 5)
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "uz"
LANGUAGES = [("uz", "O'zbekcha"), ("en", "English")]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = "Asia/Tashkent"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]  # holds the Tailwind build output (css/app.css)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Celery
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default=env("REDIS_URL", default="redis://localhost:6379/0"))
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default=CELERY_BROKER_URL)
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"

# Redis (bot FSM storage; see bot.config.get_fsm_redis_url)
REDIS_URL = env("REDIS_URL", default="redis://localhost:6379/1")

# Pluggable TTS
TTS_PROVIDER = env("TTS_PROVIDER", default="apps.common.tts.GTTSProvider")

# Telegram (Phase 1+)
BOT_TOKEN = env("BOT_TOKEN", default="")

# Bot run mode: "polling" (default) or "webhook". Webhook needs a public https
# WEBHOOK_URL; the container listens on WEBHOOK_PORT behind your reverse proxy.
BOT_MODE = env("BOT_MODE", default="polling")
WEBHOOK_URL = env("WEBHOOK_URL", default="")
WEBHOOK_SECRET = env("WEBHOOK_SECRET", default="")
WEBHOOK_PORT = env.int("WEBHOOK_PORT", default=8080)

# Telegram Mini App (web app) — public https URL of the mini app page.
# The menu shows a WebApp button only when this is set (Telegram requires https).
WEBAPP_URL = env("WEBAPP_URL", default="")

# Evening exam (Phase 2b)
EXAM_WINDOW_MINUTES = env.int("EXAM_WINDOW_MINUTES", default=60)
# How many SRS-due words the Mini App's Takrorlash list offers alongside the
# missed ones. (It used to pad the daily exam, which doubled its length.)
EXAM_REVIEW_CAP = env.int("EXAM_REVIEW_CAP", default=10)
MISSED_SWEEP_HOUR = env.int("MISSED_SWEEP_HOUR", default=1)  # daily stale-session sweep

ROLLUP_HOUR = env.int("ROLLUP_HOUR", default=2)  # nightly DailyStat rollup

# Broadcast. Telegram caps a bot at ~30 messages/second overall, so more workers
# do not help — they only produce 429s. Chunks are small so a deploy loses one.
BROADCAST_RATE = env.float("BROADCAST_RATE", default=25.0)
BROADCAST_CHUNK = env.int("BROADCAST_CHUNK", default=500)

# Admin panel (/panel/) — Telegram user ids, comma separated. Empty = nobody.
ADMIN_IDS = [
    int(x) for x in env.list("ADMIN_IDS", default=[]) if str(x).strip().lstrip("-").isdigit()
]
# Nightly DB backup -> the super admin (the FIRST id in ADMIN_IDS) in a DM.
BACKUP_HOUR = env.int("BACKUP_HOUR", default=2)
# Telegram's Bot API caps a file at 20 MB one way and 50 MB the other, so 20 is
# the number that is safe in both directions. Bigger dumps are split into parts.
BACKUP_PART_MB = env.int("BACKUP_PART_MB", default=20)

# A day only counts as done (and unlocks the next words) at this score ratio.
# MCQ sections alone are worth ~60-75% of an exam, so this is reachable without
# the writing/speaking sections — raise it if learners are coasting.
EXAM_PASS_RATIO = env.float("EXAM_PASS_RATIO", default=0.6)

# Guardian reports & referral bot (Phase 4a)
GUARDIAN_REPORT_HOUR = env.int("GUARDIAN_REPORT_HOUR", default=21)
BOT_USERNAME = env("BOT_USERNAME", default="")

# Nudges & streaks (Phase 4b)
STUDY_NUDGE_HOUR = env.int("STUDY_NUDGE_HOUR", default=14)
PRACTICE_POLL_HOUR = env.int("PRACTICE_POLL_HOUR", default=12)
PRE_EXAM_NUDGE_MINUTES = env.int("PRE_EXAM_NUDGE_MINUTES", default=30)
STREAK_MILESTONES = env.list("STREAK_MILESTONES", cast=int, default=[3, 7, 14, 30, 50, 100])

UNFOLD = {
    "SITE_TITLE": "4000 Essential Words",
    "SITE_HEADER": "4000 Essential Words",
    "SITE_SYMBOL": "school",
}
