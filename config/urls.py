from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path

from apps.accounts import views as accounts_views
from apps.adminpanel import views as adminpanel_views
from apps.catalog import views as catalog_views
from apps.mywords import views as mywords_views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", accounts_views.landing, name="landing"),
    # Web app (Faza 5): passwordless login + dashboard
    path("login/", accounts_views.login_page, name="login"),
    path("logout/", accounts_views.logout_view, name="logout"),
    path("app/", accounts_views.dashboard, name="dashboard"),
    path("app/top/", accounts_views.leaderboard, name="leaderboard"),
    path("app/api/login-link/", accounts_views.api_login_link, name="login_link"),
    path("app/api/verify-code/", accounts_views.api_verify_code, name="verify_code"),
    path("app/api/session/", accounts_views.api_session_init, name="session_init"),
    # Admin panel (/admin/ is Django's own) — one SPA for bot, Mini App and web.
    path("panel/", adminpanel_views.panel, name="panel"),
    path("panel/api/overview/", adminpanel_views.api_overview, name="panel_overview"),
    path("panel/api/users/", adminpanel_views.api_users, name="panel_users"),
    path("panel/api/users/<int:user_id>/", adminpanel_views.api_user_detail, name="panel_user"),
    path("panel/api/groups/", adminpanel_views.api_groups, name="panel_groups"),
    path("panel/api/words/", adminpanel_views.api_words, name="panel_words"),
    path("panel/api/broadcasts/", adminpanel_views.api_broadcasts, name="panel_broadcasts"),
    path("panel/api/broadcasts/<int:broadcast_id>/", adminpanel_views.api_broadcast_action,
         name="panel_broadcast_action"),
    # Telegram Mini App (word browser) + its JSON data endpoints. The same page
    # is public at /kitoblar/ for logged-out web visitors (books/units/words/reader).
    path("webapp/", catalog_views.webapp_index, name="webapp"),
    path("kitoblar/", catalog_views.webapp_index, name="books_public"),
    path("webapp/api/books/", catalog_views.api_books, name="webapp_books"),
    path("webapp/api/units/<int:book_id>/", catalog_views.api_units, name="webapp_units"),
    path("webapp/api/words/<int:unit_id>/", catalog_views.api_words, name="webapp_words"),
    path("webapp/api/words/", catalog_views.api_practice_words, name="webapp_practice_words"),
    path("webapp/api/search/", catalog_views.api_search, name="webapp_search"),
    path("webapp/api/shadowing/", catalog_views.api_shadow_clips, name="webapp_shadowing"),
    path("webapp/api/voice-sample/", catalog_views.api_voice_sample, name="webapp_voice_sample"),
    path("webapp/api/word-audio/<int:word_id>/", catalog_views.api_word_audio,
         name="webapp_word_audio"),
    path("webapp/api/profile/", catalog_views.api_profile, name="webapp_profile"),
    path("webapp/api/learned/", catalog_views.api_learned, name="webapp_learned"),
    path("webapp/api/send-pdf/<int:book_id>/", catalog_views.api_send_pdf, name="webapp_send_pdf"),
    path("webapp/api/today/", catalog_views.api_today, name="webapp_today"),
    path("webapp/api/exam/", catalog_views.api_exam, name="webapp_exam"),
    path("webapp/api/exam/submit/", catalog_views.api_submit_exam, name="webapp_exam_submit"),
    path("webapp/api/history/", catalog_views.api_history, name="webapp_history"),
    path("webapp/api/review/", catalog_views.api_review, name="webapp_review"),
    path("webapp/api/testout/units/", catalog_views.api_testout_units, name="webapp_testout_units"),
    path("webapp/api/testout/", catalog_views.api_testout, name="webapp_testout"),
    path("webapp/api/testout/submit/", catalog_views.api_testout_submit,
         name="webapp_testout_submit"),
    path("webapp/api/wards/", catalog_views.api_wards, name="webapp_wards"),
    path("webapp/api/ward/<int:learner_id>/settings/", catalog_views.api_ward_settings,
         name="webapp_ward_settings"),
    path("webapp/api/dashboard/", catalog_views.api_dashboard, name="webapp_dashboard"),
    # Personal dictionary: own words, pasted texts, marked unknown words.
    path("webapp/api/mywords/", mywords_views.api_mywords, name="webapp_mywords"),
    path("webapp/api/mytexts/", mywords_views.api_mytexts, name="webapp_mytexts"),
    path("webapp/api/mytexts/mark/", mywords_views.api_mark_text, name="webapp_mytexts_mark"),
    path("webapp/api/ward/<int:learner_id>/dashboard/", catalog_views.api_ward_dashboard,
         name="webapp_ward_dashboard"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
