# 4000 Essential Words — Bot + Web App

Telegram bot + Django web app for learning the *4000 Essential English Words*.
See `docs/superpowers/specs/` for the product vision and phase specs.

## Stack
Python 3.13 · Django 6 · uv · PostgreSQL · Redis · Celery · django-unfold · Docker Compose.

## Local development

```bash
# 1. Install deps (uv)
python -m pip install --user uv
uv sync
# NOTE: if `uv` isn't on your PATH (common with `pip install --user`,
# especially on Windows), prefix every `uv ...` command below with
# `python -m`, e.g. `python -m uv sync`, `python -m uv run pytest`.

# 2. Config
cp .env.example .env

# 3. Infra
docker compose up -d db redis

# 4. Migrate + create admin
uv run python manage.py migrate
uv run python manage.py createsuperuser   # phone like 998901234567

# 5. Import content (~4000 words + images)
uv run python manage.py import_words
uv run python manage.py sync_audio         # optional; native mp3 + gTTS fallback

# 6. Run
uv run python manage.py runserver
```

Admin: http://localhost:8000/admin/

## Bot (Telegram)

Set `BOT_TOKEN` in `.env` (get one from @BotFather), then:

```bash
docker compose up -d db redis
python -m uv run python manage.py migrate
python -m uv run python -m bot          # long-polling bot
```

Send `/start` to your bot to register and run onboarding; `/settings` to edit.
Full stack (bot in Docker): `docker compose up --build bot`.

## Daily delivery (Phase 2a)

After migrating, register the recurring Beat task once:

```bash
python -m uv run python manage.py setup_periodic_tasks
```

The `worker` + `beat` compose services then deliver each user's words at their
configured `morning_time` (on their `study_weekdays`, in their timezone).
Audio combining needs `ffmpeg` (bundled in the Docker image; install locally if
running the worker outside Docker).

The `worker` + `beat` services also run the evening exam: at each user's
`exam_time`, `dispatch_evening_exams` prompts the Mini App exam (or, without a
`WEBAPP_URL`, sends native quiz polls) over **that day's words only** — 10
delivered words → 10 quiz + 5 writing + 5 listening = 20 questions. Every exam
button carries its own `?view=exam&session=<id>`, so a prompt read the next
morning opens that exam and not today's new words. The bot's poll-answer handler
grades polls and updates each word's SM-2 schedule; `finalize_due_exams` closes
the session after `EXAM_WINDOW_MINUTES` and sends the daily report.

(Speaking is opt-in and adds a fourth half-section: with it on, 10 words → 25.)

Every answer is kept (`ExamQuestion.section` / `answer_text` / `duration_ms`), so
the Mini App's Profil tab can show **Imtihonlar tarixi** (`/webapp/api/history/`,
one exam's detail with `?session_id=`) and **Takrorlash** (`/webapp/api/review/` —
missed words plus SRS-due ones, capped by `EXAM_REVIEW_CAP`; that due half is how
an unsubmitted day's words come back, since the exam itself covers only the day).

## Group quiz

Add the bot to a Telegram group and make it an **admin**. In @BotFather run
`/setprivacy` → **Disable** so the bot receives group commands. Then a group
admin sends `/quiz` and follows the wizard (book → units → question types →
count → interval) to start a QuizBot-style quiz; the bot posts sequential quiz
polls and a leaderboard ranking each student by correct answers then speed.
`/stop` aborts a running quiz.

## Parent / Teacher reports

A parent or teacher sends `/parent` (or `/teacher`) to the bot to get a
one-time deep-link (`t.me/<bot>?start=g...`). They forward it to their
child/student, who taps it to connect. The guardian then gets a daily
progress report (words learned, exam score, streak) at `GUARDIAN_REPORT_HOUR`,
and can request it any time with `/report`. (Run `setup_periodic_tasks` once
after migrating to register the daily job.)

## Motivation & streaks

The bot nudges learners during the day: a study reminder (`STUDY_NUDGE_HOUR`),
a pre-exam reminder (`PRE_EXAM_NUDGE_MINUTES` before each learner's exam), a
streak celebration when a completed exam hits a `STREAK_MILESTONES` day count,
and a daily anonymous practice quiz-poll (`PRACTICE_POLL_HOUR`). Learners can
turn all of this off from `/settings`. (Re-run `setup_periodic_tasks` after
migrating to register the new Beat jobs.)

## Monthly leaderboard

Learners send `/top` to see the current month's leaderboard — the top 10 by
correct-answer points from completed exams (ties broken by number of study
days), plus their own rank if they're outside the top 10.

## Book PDF download

Users send `/book` and pick a volume to download it as a PDF — the uploaded
`Book.pdf` if one exists, otherwise a vocabulary PDF generated on the fly from
the book's words.

## Admin panel

One page — `/panel/` — served three ways: the bot's `/admin` command opens it as
a Mini App, and it is the same page in a browser after the normal `/login/`.
Django's own admin stays at `/admin/` for raw CRUD.

Access comes from `.env`, never from the database:

```
ADMIN_IDS=1334765613        # comma separated; empty means nobody
ROLLUP_HOUR=2               # optional, nightly stats rollup (default 2)
EXAM_PASS_RATIO=0.6         # optional, the exam bar the pacing gate uses
```

After deploying, once:

```bash
docker compose exec web python manage.py migrate
docker compose exec web python manage.py setup_periodic_tasks   # nightly rollup_daily_stats
docker compose exec web python manage.py backfill_stats --days 60   # history for the trend charts
```

**Broadcast:** forward a message to the bot as an admin, pick Forward or Copy,
pick the audience, confirm the count. It runs in the background at
`BROADCAST_RATE` (25/s — Telegram caps a bot at ~30), survives deploys by
resuming from a cursor, and can be paused from the progress message or the
panel's Broadcast tab. Failed recipients are recorded and retryable.

The panel shows the day's funnel (delivered → completed → passed), paused
learners, signups and activity trends, a searchable user list, per-learner
settings and controls (move position, waive a backlog, deactivate, delete),
group quizzes and the hardest words. Every write is recorded in `AdminAction`.

## Full stack (Docker)

```bash
docker compose up --build
docker compose exec web python manage.py import_words
```

## Tests

```bash
docker compose up -d db redis
uv run pytest
uv run ruff check .
```
