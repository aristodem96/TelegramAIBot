# Модуль: Акаунти

## Функції
- **Завантаження `.session`**: відкрити Telethon-клієнтом → `get_me()` → конвертувати в `StringSession` → зашифрувати → зберегти.
- **Логін у панелі**: номер → код → (2FA) → `StringSession`.
- **Стан акаунта**: `active` / `paused` (FloodWait до часу X) / `dead` / `disconnected`.
- **Premium**: `get_me().premium` → `is_premium`, оновлюється при кожній синхронізації.
- **Синхронізація груп**: `iter_dialogs()` → групи й супергрупи акаунта → таблиця `chats`
  (id, title, username, members_count, slowmode, права акаунта, `last_synced_at`).
- **Відключення**: видалення сесії, опційно `log_out()`.

## Модель `AccountChat` (звʼязок акаунт ↔ група)
`account_id, chat_id, rights (json), is_excluded, excluded_reason, excluded_at, consecutive_errors, last_success_at, last_error_at`
Публікації йдуть тільки по звʼязках з `is_excluded = false`.

## Модель `TgAccount`
`id, user_id, phone, tg_user_id, username, is_premium, api_id, api_hash(enc), session(enc), proxy, status,
paused_until, last_error, created_at`
