# Claude koʻrsatmalari

## Commitlar

- Commit xabarlariga **Co-Authored-By: Claude ... trailer QOʻSHILMASIN** — commitlar faqat muallifning oʻzi nomidan yoziladi.
- Commit uslubi: `feat(scope): ...` / `fix(scope): ...` (conventional commits, mavjud tarixga mos).

## Muhit eslatmalari

- Lokal db host porti **5434** (5432 — mashinadagi native PostgreSQL, 5433 — boshqa loyiha).
- Lokal va prod **har xil botlar**: kod hech qachon bot nomi/ID'siga bogʻlanmasin — faqat `.env`dagi `BOT_TOKEN`/`BOT_USERNAME` orqali.
- `media/audio/` gitga kirmaydi (lokal generatsiya qilinadi).
