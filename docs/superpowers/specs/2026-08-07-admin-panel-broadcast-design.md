# Admin panel + broadcast xizmati

**Sana:** 2026-08-07 · **Holat:** design

Ikkita mustaqil quyi-loyiha. **A — admin panel** (bot `/admin`, Mini App, web —
bitta SPA), **B — broadcast xizmati** (forward/copy, Telegram limitlari bilan).
B ning boshqaruvi A ning auth va UI'siga tayanadi, shuning uchun **avval A,
keyin B** quriladi. Har biriga alohida implementatsiya plani.

## Ko'lam farazlari (dizaynni belgilaydi)

- **50 000+ foydalanuvchi.** Ikki oqibati bor va ikkalasi ham arxitekturaviy:
  1. Telegram bitta bot uchun **~30 xabar/sekund** beradi. Ko'proq worker
     qo'shish tezlashtirmaydi — faqat 429 keltiradi. 50k ≈ **28–33 daqiqa**,
     demak broadcast deploy/restartdan omon qolishi shart.
  2. `ExamQuestion` yiliga ~18M qatorga chiqadi. "Bugungi aniqlik" ni har
     so'rovda hisoblash sekin → **kechalik rollup jadvali** kerak.
- Adminlar soni kichik (1–5), hammasi teng huquqli. Rol darajalari **yo'q**.

## Umumiy kontekst (hozirgi tizim)

- **initData auth:** `apps/common/webapp_auth.py::parse_init_data` (aiogram
  `safe_parse_webapp_init_data` + 24h yangilik tekshiruvi). `catalog/views.py`
  uni `_profile_from_request` da ishlatadi.
- **Web login:** `/login/` nonce yaratadi → `t.me/bot?start=login_<nonce>` →
  bot 6-xonali kod DM qiladi → sessiya. `apps/accounts/views.py`.
- **Django admin:** `/admin/` (django-unfold). **Band** — panelimiz `/panel/`.
- **Celery:** redis broker, `django_celery_beat` DatabaseScheduler,
  `apps/learning/management/commands/setup_periodic_tasks.py` jadvalni yozadi.
- **Bot:** aiogram 3, routerlar `bot/factory.py` da; `UserMiddleware` har
  eventga `user` + `profile` qo'shadi.
- **`bot/sender.py`:** har yuborishda **yangi Bot sessiyasi** ochadi
  (`asyncio.run` per call). Bitta xabar uchun mayli, 50k uchun falokat.
- **Kattalashib ketgan fayllar:** `templates/webapp/index.html` 1390 qator,
  `apps/catalog/views.py` 470. Panel ularga **qo'shilmaydi**.
- **Mavjud, qayta ishlatiladigan:** `apps/learning/services/dashboard.py::build_dashboard`
  (bitta o'quvchi statistikasi), `catalog/views.py::_clean_settings` (sozlama
  validatsiyasi), `apps/relations/services/guardian.py` (ward paneli — xuddi shu
  "boshqa odam sozlamasini tahrirlash" naqshi).

---

# A. Admin panel

## A0 — Auth (yagona modul)

`ADMIN_IDS` `.env` dan: `ADMIN_IDS=1334765613` (vergul bilan bir nechta).
`config/settings/base.py`:

```python
ADMIN_IDS = [int(x) for x in env.list("ADMIN_IDS", default=[]) if str(x).strip().isdigit()]
```

`apps/accounts/services/adminauth.py`:

- `is_admin(telegram_id) -> bool` — `settings.ADMIN_IDS` bo'yicha.
- `admin_from_request(request) -> TelegramAccount | None` — avval
  `X-Telegram-Init-Data` (Mini App), keyin Django sessiyasi
  (`request.user.telegram.telegram_id`). Ikkalasida ham `is_admin` tekshiriladi.
- Har panel view'i shu bitta funksiyaga tayanadi; `None` bo'lsa **403**.

DB'da admin bayrog'i **yo'q** — faqat `.env`. `User.is_staff` Django admin uchun
qoladi va bunga aloqasi yo'q.

## A1 — Rollup: `DailyStat`

Yangi app `apps/adminpanel/`. Model `DailyStat` (bitta qator = bitta kun):

| maydon | ma'no |
|---|---|
| `date` (unique) | sana |
| `new_users` | `User.date_joined` o'sha kunda |
| `active_users` | o'sha kunga `DailySession` bor va `status != pending` bo'lgan **noyob** foydalanuvchilar. **DAU shu**, WAU = oxirgi 7 kun uchun jonli `COUNT(DISTINCT user)` |
| `delivered` / `completed` / `passed` | o'sha kungi sessiyalar: yetkazilgan, yakunlangan, `DailySession.passed` bo'yicha o'tgan |
| `answers` / `correct` | o'sha kungi sessiyalarning `ExamQuestion` yig'indisi |
| `blocked` | rollup vaqtidagi umumiy `blocked_bot=True` soni (kumulyativ snapshot, kunlik o'sish emas) |

- Celery `rollup_daily_stats` — har kuni (`ROLLUP_HOUR`, default 2) **kechagi**
  kunni yozadi (`update_or_create`, ya'ni qayta ishga tushirish xavfsiz).
- `backfill_stats` management buyrug'i — tarixni bir marta to'ldirish.
- Panel **trendlarni** shu jadvaldan oladi; "bugun" va umumiy jamlar jonli
  sanaladi (kichik, indekslangan so'rovlar).

## A2 — Stats API

Butun agregat mantiq `apps/adminpanel/services/stats.py` da; view'lar faqat
auth + JSON. Endpointlar (hammasi `@csrf_exempt`, auth = A0):

| endpoint | qaytaradi |
|---|---|
| `GET /panel/api/overview/` | bugun/7/30 kun: yangi foydalanuvchilar, DAU/WAU, yetkazilgan/topshirilgan/o'tgan, aniqlik %, pauzadagilar, bloklaganlar + `DailyStat` trend massivi |
| `GET /panel/api/users/` | sahifalangan ro'yxat: `q` (ism/username/telegram_id), `status` (all/active/paused/blocked/inactive), `book`, `unit`, `page` |
| `GET /panel/api/users/<id>/` | bitta o'quvchi: profil, sozlamalar, pozitsiya, oxirgi 10 sessiya, `build_dashboard` natijasi, o'rganilayotgan so'zlar |
| `POST /panel/api/users/<id>/` | amallar (A5) |
| `GET /panel/api/groups/` | guruh quizlari: sessiyalar, ishtirokchilar soni, natijalar |
| `GET /panel/api/words/` | eng ko'p xato qilinadigan so'zlar, unitlar bo'yicha taqsimot |

Har ro'yxat **server tomonda** filtrlanadi va sahifalanadi (`LIMIT/OFFSET`,
sahifa 50). Hech qachon to'liq jadval yuklanmaydi.

**Marshrutlar** (`config/urls.py`): `panel/` (sahifa), `panel/api/…` (yuqoridagi
jadval) va B qismdan `panel/api/broadcasts/`. Django admin `/admin/` tegilmaydi.

## A3 — SPA

`templates/admin/panel.html` — o'zining sahifasi, `webapp/index.html` ga
tegilmaydi. Dizayn tili mavjud "highlighter gold" bilan bir xil (Tailwind
Docker build'da `templates/**` ni skanerlaydi, shuning uchun yangi klasslar
avtomatik kompilyatsiya bo'ladi).

Tablar: **Dashboard** (raqam kartalari + inline-SVG trend grafiklari — mavjud
dashboard grafiklari naqshi) · **Foydalanuvchilar** (qidiruv, filtr, ro'yxat →
karta) · **Guruhlar** · **So'zlar** · **Broadcast** (B qism).

Bitta sahifa ikkala muhitda: Telegram ichida `initData` sarlavhasi bilan,
brauzerda sessiya bilan. Sahifa `/panel/` da `admin_from_request` bilan
himoyalanadi (admin bo'lmasa 403 sahifa).

## A4 — Bot `/admin`

`bot/handlers/admin.py`, `bot/factory.py` ga registratsiya. Faqat `is_admin`
uchun (filtr sifatida, boshqalarga javob bermaydi — komanda mavjudligini ham
oshkor qilmaydi).

- `/admin` → qisqa matn (bugungi asosiy raqamlar) + inline `📊 Panel` WebApp
  tugmasi (`WEBAPP_URL` asosidagi `/panel/` URL) + `📣 Broadcast` tugmasi.
- `WEBAPP_URL` yo'q bo'lsa — faqat matn statistika.

## A5 — To'liq boshqaruv amallari

`POST /panel/api/users/<id>/` `{action, ...}`. Har biri `AdminAction` yozuvini
qoldiradi (`admin_telegram_id`, `action`, `target_user`, `payload`, `created_at`).

| amal | ma'no |
|---|---|
| `settings` | sozlamalarni saqlash — `_clean_settings` qayta ishlatiladi (trust boundary allaqachon tayyor) |
| `position` | Book/Unit ni ko'chirish (`current_book/current_unit/current_word_order`) |
| `waive` | **pauzani ochish** — qarz sessiyalarini `waived=True` qiladi |
| `activate` / `deactivate` | `LearningProfile.is_active` |
| `delete` | foydalanuvchini o'chirish — ikki bosqichli tasdiq (UI'da yozib tasdiqlash) |

**`DailySession.waived` (yangi maydon, migratsiya).** `deliver.py::_debt_sessions`
`waived=True` sessiyani **o'tkazib yuboradi** (qarz emas), lekin tarixni
o'zgartirmaydi — ball ham, holat ham soxtalashtirilmaydi. Bu `score` ni qo'lda
yozishdan yagona halol farqi.

## A6 — Indekslar (50k uchun majburiy)

`DailySession.date` (hozir faqat `(user, date)` kompozit unique bor — faqat sana
bo'yicha filtr undan foydalana olmaydi), `TelegramAccount.blocked_bot`,
`User.date_joined`, `LearningProfile.current_unit`.

---

# B. Broadcast xizmati

## B1 — Modellar (`apps/adminpanel/models.py`)

**`Broadcast`:** `from_chat_id`, `message_id` (manba xabar), `mode`
(`forward|copy`), `audience` (`all|active|book`), `audience_book` (ixtiyoriy),
`status` (`running → paused|done|cancelled|failed`), `cursor_id` (oxirgi
ishlangan `TelegramAccount.id`), `total`, `sent`, `blocked`, `failed`,
`created_by_telegram_id`, `progress_chat_id`, `progress_message_id`, vaqtlar.

Qator **faqat tasdiqdan keyin** yaratiladi va darrov `running` bo'ladi —
tasdiqgacha bo'lgan holat aiogram FSM'da turadi, DB'da "draft" axlati qolmaydi.

**`BroadcastFailure`:** `broadcast`, `telegram_id`, `reason` — **faqat xato
bo'lganlar**. 50k qator/broadcast yozilmaydi; kursor qayta tiklanish uchun
yetarli, xatolar jadvali esa qayta urinish uchun.

**Auditoriya ta'riflari (aniq):**
- `all` — `TelegramAccount.blocked_bot=False`
- `active` — yuqoridagi + `LearningProfile.is_active=True, onboarded=True`
- `book` — `active` + `current_book=<N>`

## B2 — Yuborish qatlami

`bot/broadcast_sender.py::send_chunk(mode, from_chat_id, message_id, telegram_ids, rate) -> ChunkResult`

- **Bitta `asyncio.run`, bitta Bot sessiyasi butun chunk uchun** (hozirgi
  `sender.py` naqshi 50k da ishlamaydi).
- `forward` → `bot.forward_message`, `copy` → `bot.copy_message`.
- Sur'at: token-bucket, `BROADCAST_RATE` (default **25/s**, `.env` bilan).
- Xatolar (har foydalanuvchi uchun alohida, sikl to'xtamaydi):
  - `TelegramRetryAfter` → `retry_after` kutiladi va **o'sha foydalanuvchi qayta
    urinib ko'riladi** (bir marta; ikkinchi 429 da failure yoziladi). Har 429 dan
    keyin joriy chunk sur'ati **yarmiga** tushadi (pastki chegara 5/s); keyingi
    chunk yana sozlangan sur'atdan boshlaydi.
  - `TelegramForbiddenError` → `blocked_bot=True`, `blocked++`.
  - `TelegramBadRequest` (chat topilmadi, akkaunt o'chirilgan) → `failed++` +
    `BroadcastFailure`.
  - Tarmoq/boshqa xato → `failed++` + `BroadcastFailure` (keyin retry pass).
- Natija: `(sent, blocked, failed, failures[])` — **DB'ga yozish bu qatlamda
  emas**, chaqiruvchi task yozadi (yuborish mantiqi toza qoladi, test oson).

## B3 — Chunk task

`apps/adminpanel/tasks.py::run_broadcast(broadcast_id)`:

1. `Broadcast` ni oladi; `status != running` bo'lsa (pauza/bekor) — chiqadi.
2. `cursor_id` dan keyingi **`BROADCAST_CHUNK`** (default 500) ta
   `TelegramAccount.id` ni auditoriya filtri bilan oladi.
3. Bo'sh bo'lsa → `status=done`, yakuniy hisobot xabari, chiqish.
4. `send_chunk(...)` → hisoblagichlarni va `cursor_id` ni **bitta transaksiyada**
   yangilaydi (uzilsa qayta boshlash xavfsiz).
5. Progress xabarini tahrirlaydi — **har chunkda bir marta** (≈20 s, ya'ni
   Telegram'ning xabar tahrirlash limitidan ancha pastda).
6. `run_broadcast.apply_async((broadcast_id,), countdown=0)` — **o'zini qayta
   navbatga qo'yadi**. Har task ~20 s, ya'ni deploy/restart ko'pi bilan bitta
   chunkni yo'qotadi va u kursordan davom etadi.

Alohida `broadcast` queue — kunlik yetkazish/imtihon tasklarini bloklamaydi.

`retry_failed(broadcast_id)` — `BroadcastFailure` bo'yicha ikkinchi o'tish.

## B4 — Bot oqimi (FSM)

`bot/handlers/admin_broadcast.py`, faqat admin shaxsiy chatida:

1. Admin botga xabar **forward** qiladi (matn, rasm, video, hujjat — farqi yo'q).
   **Faqat forward qilingan xabar** oqimni boshlaydi; oddiy yozilgan xabarlar
   tegilmaydi (aks holda har admin xabari broadcast so'raydi).
2. Bot: `📤 Forward | 📋 Copy | ❌ Bekor`.
   - **Forward** — manbasi ko'rinadi (kanal/odam nomi bilan).
   - **Copy** — `copyMessage`, manbasiz, "toza" xabar.
3. Keyin: `Kimga: 👥 Hamma | ✅ Faqat faollar | 📚 Kitob bo'yicha`.
4. Tasdiq: **"N ta foydalanuvchiga yuborilsinmi?"** → `✅ Ha, yubor | ❌ Bekor`.
5. `Broadcast` yaratiladi (`status=running`), `run_broadcast.delay(...)`,
   progress xabari yuboriladi va tahrirlanib turadi:
   `12 340 / 50 000 · ✅ 11 980 · 🚫 312 · ⚠️ 48 · ~18 daq` + `⏸ To'xtatish`.
6. `⏸ To'xtatish` → `status=paused` (task keyingi chunkda o'zi to'xtaydi),
   `▶️ Davom ettirish` bilan qayta yuriladi.

## B5 — Panelda kuzatish

Panelning **Broadcast** tabi: tarix ro'yxati (sana, rejim, auditoriya, natija),
ishlayotganining jonli progressi (`GET /panel/api/broadcasts/`), `retry_failed`
tugmasi. Yangi broadcast **faqat botdan** boshlanadi (manba xabar Telegram'da
bo'lishi kerak) — panel boshqaruv va kuzatuv uchun.

---

## Migratsiyalar

1. `adminpanel.0001` — `DailyStat`, `Broadcast`, `BroadcastFailure`, `AdminAction`.
2. `learning.00XX` — `DailySession.waived` (default `False`) + `date` indeksi.
3. `accounts.00XX` — `TelegramAccount.blocked_bot`, `User.date_joined` indekslari.
4. `learning.00XX` — `LearningProfile.current_unit` indeksi.

Barchasi qo'shimcha (additive), ma'lumot yo'qotmaydi, mavjud kodni buzmaydi.

## Testlar

- **Auth:** admin emas → 403; soxta/eskirgan initData → 401; sessiya bilan admin
  → 200; `ADMIN_IDS` bo'sh bo'lsa hech kim kira olmaydi.
- **Stats:** rollup hisob-kitobi, `backfill_stats` idempotentligi, ro'yxat
  filtrlari va sahifalash chegaralari.
- **Amallar:** `waive` qarzni ochishi (`_debt_sessions` uni o'tkazib yuborishi),
  `position` ko'chirishi, `deactivate` yetkazishni to'xtatishi, har amal
  `AdminAction` yozishi.
- **Broadcast sender** (Bot to'liq mock): 429 → backoff va qayta urinish,
  `Forbidden` → `blocked_bot=True`, `BadRequest` → failure yozuvi, sur'at
  cheklovi.
- **Chunk task:** kursor davom etishi, `paused`/`cancelled` da to'xtashi,
  tugaganda `done` bo'lishi, hisoblagichlar yig'indisi.

## Ataylab qilinmaydigan narsalar (YAGNI)

Rol darajalari (hamma admin teng) · rejalashtirilgan (scheduled) broadcast ·
A/B test · har foydalanuvchiga yetkazish yozuvi · broadcast ichida tugma/klaviatura
tahriri (manba xabar qanday bo'lsa shundayligicha ketadi) · panelda kontent
tahriri (so'z/kitob CRUD — bu `/admin/` da bor).

## Yetkazish tartibi

**A** (auth → rollup → stats API → SPA → bot `/admin` → amallar) → **B**
(modellar → sender → task → bot oqimi → panel tab). Har biri alohida plan,
alohida commit'lar seriyasi.
