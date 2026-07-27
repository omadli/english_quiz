# Learner pacing: start-today, missed-day handling, test-out, exam sizing

**Sana:** 2026-07-27 · **Holat:** design

Bir mavzu — foydalanuvchi o'z sur'atini boshqarishi — ostidagi 4 ta mustaqil
xususiyat. Har biri alohida ham shippab bo'ladi, lekin bitta spec/plan.

## Umumiy kontekst (hozirgi tizim)

- `run_delivery` (`services/deliver.py`) har study-day `morning_time`da bugungi
  `DailySession` yaratadi, so'zlarni yuboradi va `advance_position` bilan
  pointer'ni oldinga suradi — **imtihon topshirilgan-topshirilmaganidan qat'i
  nazar**.
- `next_words` (`services/delivery.py`) faqat pointer'dan **oldingi** so'zlarni
  beradi (`order__gt`). Demak imtihon qilinmagan kun so'zlari pointer ortida
  qolib **abadiy yo'qoladi**.
- `Word.order` **1-indexed**; `current_word_order=0` — birinchi so'zdan past
  sentinel. `advance_position` pointer'ni oxirgi yuborilgan so'zga qo'yadi.
- Imtihon (Mini App, `services/exam_app.py::build_exam`) `select_exam_words`
  poolidan (kunlik so'zlar + muddati kelgan SRS-review, cap bilan) seksiyalar
  quradi. Makeup: `api_exam` bugungi + kechagi (`today-1`) imtihonni qaytaradi.
- Onboarding (`bot/services/users.py`, `bot/handlers/{start,onboarding}.py`)
  pozitsiyani book1/unit1 ga qo'yadi, lekin **darrov yetkazmaydi** — birinchi
  so'zlar keyingi ertalab keladi.

---

## F1 — Bugundan boshlash (darrov, tanlovsiz)

**Muammo:** bugun ro'yxatdan o'tgan foydalanuvchi birinchi so'zlarni ertaga
ertalab oladi (morning_time o'tib ketgan bo'lsa).

**Yechim:** onboarding tugagan zahoti `deliver_daily_words.delay(user_id)`
navbatga qo'yiladi.

- Ikki tugash yo'li bor: `onboarding.py::save_wizard` (wizard) va
  `start.py::use_defaults` (default). Ikkalasiga ham enqueue qo'shiladi.
- `run_delivery` sana bo'yicha idempotent (`get_or_create` + DELIVERED holatini
  tekshiradi) — 07:00 dispatch ikki marta yetkazmaydi.
- **Faqat birinchi onboardda** enqueue qilinadi. MUHIM: settings tahriri ham
  wizard'ni qayta kiritib `save_wizard`ga tushadi, shuning uchun guard majburiy.
  `apply_wizard_data` allaqachon `first_time = not profile.onboarded` hisoblaydi —
  enqueue shu `first_time` bo'yicha (masalan `apply_wizard_data` ichida yoki u
  qaytargan flag bo'yicha). `use_defaults` faqat onboardingда (intro faqat
  onboarded emas holatda), shuning uchun u shartsiz enqueue qila oladi.
- Hafta-kunidan qat'i nazar darrov yetkaziladi (foydalanuvchi o'zi hozir
  boshlashni tanladi). Keyin jadval o'z study-weekday'larida davom etadi.
- Async handlerdan `.delay()` (sync, tez broker publish) — `sync_to_async` bilan
  o'raladi. `apps.learning.tasks` importi funksiya ichida (circular importdan
  saqlanish uchun).

**O'zgarishlar:** 2 handlerga ~2 qatordan. Model/migration yo'q.

---

## F2 — Bir necha kun qoldirilsa: eskisini tashlab yuborish + xabar

**Muammo (asosiy zarar):** `advance_position` har yetkazishda pointer'ni suradi,
`next_words` faqat oldinga qaraydi — imtihon qilinmagan kun so'zlari pointer
ortida qolib **abadiy takrorlanmaydi**. Makeup faqat `today-1`gacha yetadi, ya'ni
2 kunlik backlog oddiy oqim orqali yopilmaydi.

**Yechim:** `today-2` va undan eski tugallanmagan sessiyalarni "MISSED" qilib
yopish, ularning so'zlarini SRS-review'ga qaytarish, foydalanuvchiga xabar.

- Yangi status: `DailySession.Status.MISSED` (+ migration).
- Yangi kunlik Celery task `abandon_stale_sessions`:
  - Har active+onboarded profil uchun `local_today = now(profile.tz).date()`.
  - `date <= local_today - 2` VA status ∈ {PENDING, DELIVERED, EXAM_SENT}
    sessiyalar → status `MISSED`.
  - O'sha sessiyalarning so'zlari uchun `WordProgress` (KNOWN'dan tashqari) →
    `status=LEARNING`, `next_review=local_today`. Shunda `select_exam_words`
    ularni keyingi imtihonlarga review sifatida qo'shadi (cap bilan) — so'zlar
    yo'qolmaydi.
  - Foydalanuvchiga **bitta** xabar (har run'da bir marta, jami son bilan):
    "N kun imtihon o'tkazib yuborildi — o'sha so'zlar keyingi imtihonlaringizda
    takrorlanadi."
- **Chegara `today-2`** — o'ylab topilgan raqam emas: makeup bugun+kecha'ni
  qamraydi, sessiya aynan makeup oynasidan o'tganda yopilmas bo'ladi.
- `setup_periodic_tasks`ga kunlik crontab (masalan 02:00) qo'shiladi. Sana +2
  kunlik grace tufayli aniq soat muhim emas.
- Yangi so'z yetkazish davom etadi (tashlab yuborish, to'xtatish emas — sizning
  tanlovingiz). Vasiylar misslarni mavjud hisobotlar orqali ko'radi.

**O'zgarishlar:** 1 migration, 1 task, 1 nudge string, `setup_periodic_tasks`ga
1 crontab, test.

---

## F3 — Test-out ("men bu unitlarni bilaman")

**Muammo:** book1/unit1'dan majburiy boshlash; oldingi unitlarni biladigan
foydalanuvchi ularni qayta o'rganishga majbur.

**Asosiy cheklov:** pozitsiya — bitta chiziqli pointer, `next_words` faqat
oldinga qaraydi. Yiqilgan unitdan **o'tib ketish** uni abadiy yo'qotadi. Shuning
uchun test-out **uzluksiz oraliq** bo'ylab ishlaydi (tarqoq unit tanlovi emas) —
va shu tufayli `next_words`ga tegish shart emas.

**Oqim:**
1. Mini App'da yangi ko'rinish: `current_unit`'dan boshlab qancha oldinga
   bilishini tanlash — **maqsad unit** (uzluksiz oraliq `[current .. target]`).
2. Server har unitdan ~5 so'z sample qiladi → MCQ test (reuse `_mcq`,
   `_distractors`). To'g'ri javoblar sizib chiqmaydi.
3. Server-side baholash (`_check`); **har unit ≥80%** bo'lsa "passed".
4. `current_unit`'dan boshlab **uzluksiz passed prefix** bo'ylab pointer suriladi
   (`advance_position` — oxirgi passed unitning oxirgi so'ziga). Birinchi yiqilgan
   unit yangi `current` bo'ladi — hech narsa o'tkazib yuborilmaydi/yo'qolmaydi.
5. Passed unit so'zlari: `WordProgress` `KNOWN` (`next_review=null` — review
   rotatsiyasiga tushmaydi, imtihonni bosmaydi) + `mark_learned` (dashboard sanog'i).
6. `DailySession` yo'q, streak'ga ta'sir yo'q.

**Yangi kod:** `services/testout.py` (`build_testout`, `submit_testout`),
2 API endpoint (`api_testout` build + `api_testout_submit`), Mini App UI.
Reuse: `advance_position`, `mark_learned`, `_mcq`, `_check`, `_distractors`.

**Sozlama:** `TESTOUT_PASS_RATIO = 0.8`, `TESTOUT_SAMPLE_PER_UNIT = 5`.

**Chekka holatlar:**
- Unit mid-way boshlangan bo'lsa ham butun unit test qilinadi; passed → oxirigacha
  suriladi (KNOWN qayta yozish idempotent).
- Unitda 5 tadan kam so'z → `min(5, count)`.
- Katta oraliq = uzunroq test (5/unit). Kerak bo'lsa keyin umumiy savol soni
  cheklanadi (`ponytail:` — hozircha 5/unit).

---

## F4 — Imtihon hajmi tanlangan so'zlar soniga bog'lansin

**Muammo:** `build_exam` qattiq `sample(5)` + `sample(3)`×2 — foydalanuvchi 10 yoki
20 so'z tanlasa ham har doim 11 savol.

**Yechim:** seksiya o'lchamlari imtihon poolidan (`select_exam_words` = kunlik +
review) kelib chiqadi:
- **quiz** — pool'ning **hammasi**,
- **listening (audio)** — yarmi (`max(1, len//2)`), mustaqil sample,
- **writing** — yarmi, mustaqil sample,
- **speaking** — yarmi (agar `speaking_enabled`).

N=10 → 10/5/5/(5). N=20 → 20/10/10/(10). Review so'zlar pool'da saqlanadi va
quizga ham kiradi (spaced-repetition uchun). Har qo'shimcha seksiya mustaqil
yarmini oladi (seksiyalararo takror bo'lishi mumkin — hozirgi xatti-harakat,
eng oz o'zgarish).

Grading allaqachon **so'z bo'yicha** (`submit_exam`: so'z har seksiyada to'g'ri
bo'lsagina "correct"), `session.total` = yaratilgan savollar — katta imtihon ham
xatosiz baholanadi, hisobot/streak/dashboard mos qoladi.

**O'zgarishlar:** faqat `build_exam` (~5 qator). Model o'zgarmaydi.

---

## Ataylab qoldirilgan (YAGNI)

- **F1'da tanlov (bugun/ertaga) yo'q** — darrov yetkazish tanlandi.
- **F2'da pause yo'q** — tashlab yuborish tanlandi; inactive userга yetkazish
  davom etadi (`ponytail:` kerak bo'lsa keyin pause qo'shiladi).
- **F3 tarqoq unit tanlovi yo'q** — uzluksiz oraliq (chiziqli pointer invarianti).
  Cross-book oldinga surish tabiiy ishlaydi, lekin UI v1 joriy pozitsiyadan
  oldinga ro'yxat.
- **F4 disjoint yarim taqsimot yo'q** — har seksiya mustaqil sample.

## Tekshiruv (test rejasi)

- **F1:** onboarding tugashi → `deliver_daily_words.delay` chaqirilishi (mock);
  ikkinchi (settings) save enqueue qilmasligi; idempotentlik (07:00 dispatch
  ikkilamasligi).
- **F2:** `today-2` sessiya MISSED bo'lishi; `today-1` (makeup) tegilmasligi;
  so'zlar LEARNING+next_review bo'lishi; xabar bir marta; COMPLETED tegilmasligi.
- **F3:** passed prefix bo'yicha pointer surilishi; birinchi fail'da to'xtash;
  passed so'zlar KNOWN+learned; yiqilgan/keyingi unit yo'qolmasligi; <80% pass
  bermasligi; foreign/eski so'z submitini rad etish.
- **F4:** N=10 va N=20 uchun quiz=hammasi, boshqalar=yarmi; speaking on/off;
  grading va total to'g'riligi; bo'sh pool → `{"sections": []}`.
