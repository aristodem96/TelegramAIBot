# 02 — Архітектурні рішення (ADR)

Статуси: `Proposed` → `Accepted` / `Rejected`. Рекомендація позначена ⭐.

| # | Питання | Варіанти | Статус |
|---|---|---|---|
| 001 | Інтерфейс | ⭐ Веб-панель на сервері · Десктоп · Telegram Mini App | Accepted — веб-панель |
| 002 | Backend | ⭐ FastAPI + SQLAlchemy 2 (async) + Alembic · Django | Accepted — FastAPI |
| 003 | База даних | ⭐ PostgreSQL · SQLite (тільки для локальної розробки) | Accepted — PostgreSQL |
| 004 | Черга / розклад | ⭐ Redis + arq (async, легкий) · Celery · APScheduler в одному процесі | Accepted — Redis + arq |
| 005 | Frontend | ⭐ React + Vite + TypeScript · Vue 3 · HTMX (server-rendered) | Accepted — React + Vite + TS |
| 006 | Підключення акаунтів | ⭐ Обидва: завантаження `.session` + логін номер/код/2FA у панелі | Accepted — обидва способи |
| 007 | `api_id` / `api_hash` | ⭐ Свій у кожного користувача (з дефолтом сервісу) · Один на сервіс | Accepted — свій + дефолт |
| 008 | Формат введення постів | ⭐ Візуальний редактор + HTML · Імпорт з «Збереженого» в Telegram · Markdown | Accepted — редактор + імпорт |
| 009 | Проксі для акаунтів | ⭐ Опційний проксі на акаунт · Без проксі | Accepted — опційний на акаунт (SOCKS5/HTTP/MTProto) |
| 010 | Авторизація в панелі | ⭐ Email + пароль · Telegram Login Widget · Обидва | Accepted — email + Telegram Login |
| 011 | Деплой | ⭐ Docker Compose на VPS · Kubernetes | Accepted — VPS + Docker Compose, деплой через GitHub Actions |
| 012 | Тарифікація | Ліміти: к-сть акаунтів, груп, публікацій/день, AI-токенів — значення визначає власник | Accepted — 3 пакети, USDT; цифри — чернетка в billing.md |
| 013 | Локальна розробка | ⭐ Docker Compose для запуску + `uv` venv (Python 3.12) у `backend/.venv` тільки для IDE | Accepted |

## Деталі

### ADR-006 Підключення акаунтів
`.session` (SQLite-файл Telethon) при завантаженні конвертується в `StringSession` і зберігається зашифровано в БД.
Логін у панелі: `send_code_request` → код → (2FA пароль) → `StringSession`. 2FA-пароль не зберігається.

### ADR-008 Формат введення постів
Premium-емодзі — це `MessageEntityCustomEmoji(document_id)`, тому формат має зберігати entities, а не лише текст.
- **Редактор + HTML**: `<tg-emoji emoji-id="...">😀</tg-emoji>`, `<b>`, `<i>`, `<a>`, `<blockquote>`, `<tg-spoiler>`... Зберігаємо як `text + entities` (JSON).
- **Імпорт із Telegram**: користувач складає пост у звичайному клієнті, надсилає у «Збережене» → програма копіює його з усіма entities і медіа. Найзручніше для Premium-емодзі (не треба знати `emoji-id`).
- Рекомендація: обидва, внутрішній формат — `text + entities`.

### ADR-007 `api_id` / `api_hash`
Отримується на my.telegram.org. Власний у кожного користувача — менше ризиків для сервісу; дефолтний — простіший онбординг.
