# 01 — Архітектура

> Стек нижче — рекомендований, фіксується в `02-decisions.md`.

## Чому веб-панель (рекомендація, ADR-001)
| Критерій | Веб-панель на сервері | Десктоп |
|---|---|---|
| Будь-який пристрій | ✅ браузер, телефон, PWA | ❌ окремі збірки, мобільних немає |
| Розклад працює 24/7 | ✅ на сервері | ❌ тільки поки ПК увімкнений |
| Контроль підписки | ✅ на сервері | ⚠️ ліцензії, кряки |
| Оновлення | ✅ миттєво | ❌ автооновлення, підписування збірок |

Розклад вимагає постійно працюючого процесу → Telethon-клієнти живуть на сервері, інтерфейс — веб.
Пізніше можна додати Telegram Mini App як мобільний фронт.

## Компоненти
```
 Браузер / PWA
      │ HTTPS
      ▼
 ┌────────────────┐     ┌────────────┐
 │ API (FastAPI)  │◄───►│ PostgreSQL │
 └──┬─────────┬───┘     └────────────┘
    │         │         ┌────────────┐
    │         └────────►│   Redis    │ черга, локи, кеш
    │  CryptoBot        └─────┬──────┘
    │  webhook                ▼
    │                  ┌────────────┐
    │                  │ Scheduler  │ ставить задачі на час публікації
    │                  └─────┬──────┘
    │                        ▼
    │                  ┌─────────────┐     ┌──────────┐
    │                  │ TG Worker   │────►│ Telegram │
    │                  │ пул Telethon│     └──────────┘
    │                  └─────────────┘
    ▼
 ┌────────────┐
 │ AI service │──► Anthropic API (Haiku)
 └────────────┘
```

- **API** — авторизація, CRUD, підключення акаунтів, валідація постів, вебхуки оплат, ліміти тарифів.
- **Scheduler** — перетворює кампанії на задачі `publish(publication_id)`.
- **TG Worker** — пул Telethon-клієнтів (усі підключені акаунти всіх користувачів, паралельно; кожен акаунт — власна черга
  і rate limit): публікація, синхронізація груп, pre-flight перевірки, FloodWait. Воркерів можна масштабувати горизонтально,
  акаунти розподіляються між ними.
  Один акаунт = один воркер одночасно (лок у Redis), інакше `AUTH_KEY_DUPLICATED`.
- **Validator** — спільна бібліотека (`services/posting/validator.py`), викликається і в API (при збереженні), і у воркері (перед відправкою).
- **AI service** — обгортка над Anthropic SDK, шаблони завдань, облік токенів за тарифом.
- **Billing** — тарифи, інвойси CryptoBot, підписки.

## Структура репозиторію (створюється після прийняття ADR)
```
TelegramAIBot/
├── CLAUDE.md, README.md, docs/
├── backend/
│   ├── app/
│   │   ├── api/            # роутери: auth, accounts, chats, posts, campaigns, ai, billing
│   │   ├── core/           # config, security, logging, tg_limits
│   │   ├── db/             # engine, base, alembic
│   │   ├── models/         # SQLAlchemy
│   │   ├── schemas/        # Pydantic
│   │   ├── services/
│   │   │   ├── telegram/   # client pool, login flow, chat sync, publisher, rate limiter
│   │   │   ├── posting/    # кампанії, розклад, validator, parser (HTML ⇄ entities)
│   │   │   ├── ai/         # Anthropic, шаблони завдань
│   │   │   └── billing/    # CryptoBot, тарифи
│   │   └── workers/        # scheduler, tg_worker
│   ├── tests/
│   └── pyproject.toml
├── frontend/
├── deploy/                 # docker-compose, nginx, .env.example
└── .gitignore
```
