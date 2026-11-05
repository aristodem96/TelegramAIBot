# Модуль: Акаунти

## Функції
- **Завантаження `.session`**: відкрити Telethon-клієнтом → `get_me()` → конвертувати в `StringSession` → зашифрувати → зберегти.
- **Логін у панелі**: номер → код → (2FA) → `StringSession`.
- **Стан акаунта**: `active` / `paused` (FloodWait до часу X) / `dead` / `disconnected`.
- **Premium**: `get_me().premium` → `is_premium`, оновлюється при кожній синхронізації.
- **Синхронізація груп і каналів**: `iter_dialogs()` → групи, супергрупи, а також канали з привʼязаною групою обговорення
  (коментарі) → таблиця `chats`
  (id, title, username, members_count, slowmode, права акаунта, `last_synced_at`).
- **Відключення**: видалення сесії, опційно `log_out()`.

## Масове редагування профілів
Користувач вибирає кілька акаунтів і змінює профіль усім одразу.
- **Поля**: імʼя, прізвище, bio (70 символів, Premium — 140, уточнити), username, аватар.
- **Шаблони зі змінними**: `{brand}`, `{n}` (номер акаунта), `{city}` тощо — напр. «Підтримка {brand} #{n}».
- **AI-заповнення**: користувач описує бренд/роль акаунтів (напр. «менеджери магазину X, дружній тон») →
  Haiku генерує варіанти імен-ролей і bio для кожного акаунта, різні між собою, в межах лімітів довжини.
  Аватари — з завантажених користувачем зображень (розподіл по акаунтах).
- **Превʼю перед застосуванням**: таблиця «акаунт → нові значення», можна відредагувати будь-яку клітинку.
- **Застосування**: черга по акаунтах із паузою між змінами (зміни профілю часто дають FloodWait), результат по кожному акаунту.
- **Історія і відкат**: попередні значення профілю зберігаються, можна повернути.
- Telethon: `UpdateProfileRequest`, `UpdateUsernameRequest`, `UploadProfilePhotoRequest`.

## Модель `AccountChat` (звʼязок акаунт ↔ група)
`account_id, chat_id, rights (json), is_excluded, excluded_reason, excluded_at, consecutive_errors, last_success_at, last_error_at`
Публікації йдуть тільки по звʼязках з `is_excluded = false`.

## Модель `TgAccount`
`id, user_id, phone, tg_user_id, username, is_premium, api_id, api_hash(enc), session(enc), proxy, status,
paused_until, last_error, created_at`
