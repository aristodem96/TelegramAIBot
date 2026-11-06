# Модуль: Акаунти

## Функції
- **Завантаження `.session`**: відкрити Telethon-клієнтом → `get_me()` → конвертувати в `StringSession` → зашифрувати → зберегти.
- **Два варіанти імпорту `.session`:**
  - **з `.json`** (файл поруч з тією ж назвою): беруться `app_id`/`app_hash` і параметри пристрою
    (`device`, `sdk`, `app_version`, мова `lang_code`/`system_lang_code`) — акаунт підключається тим самим застосунком і пристроєм;
    мова береться з `lang_code`, а `lang_pack` — лише якщо там код мови (у tdesktop-форматі `lang_pack = "tdesktop"` — це назва клієнта).
    Від мови залежить, якою мовою відповідає @SpamBot;
  - **без `.json`**: `api_id`/`api_hash`, вказані користувачем, або дефолтні сервісу (`TG_DEFAULT_*`).
  - Пріоритет: введені вручну > `.json` > дефолтні. Поле `twoFA` з `.json` не зберігається.
  - `.session` не містить `api_id`/`api_hash`; `api_id` Telegram потребує при кожному підключенні, `api_hash` — тільки при логіні.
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
paused_until, last_error, bad_request_streak, spam_status, spam_until, spam_checked_at, created_at`

## Спамблок (ADR-019)
- Підозра: `PeerFlood` / `UserRestricted` або 3 «голі» `BadRequestError` поспіль (`bad_request_streak`, успішна дія обнуляє).
- Підозра → пауза 30 хв (`last_error = SPAM_SUSPECTED`) → задача воркера `spam_check`: `/start` у @SpamBot (не частіше 1 разу на 10 хв).
- Відповідь: `limited` → пауза до дати від SpamBot (без дати 24 год, `last_error = SPAM_BLOCK`); `free` → повернути в роботу
  (лише якщо пауза була через спам; FloodWait лишається); немає відповіді → пауза 6 год.
- **FloodWait ≥ 60 с** (публікація, вступ, активність) → SpamBot пишемо одразу: у частини акаунтів «мут» тримається, доки акаунт
  не напише @SpamBot. `free` → пауза FloodWait скорочується до повтору через 5 хв; якщо FloodWait справжній — Telegram дасть його знову.
  Якщо саме повідомлення SpamBot отримало FloodWait — перевірка повториться після нього. Після `free` FloodWait сам по собі
  не запускає нову перевірку 6 год (`SPAM_RECHECK_AFTER_FREE_HOURS`); підозра на спамблок — запускає завжди.
- Подія `SPAM_CHECK` (`status, until, trigger, text`). Ручна перевірка: `uv run python -m app.cli account spamcheck <id>`.
- Тексти SpamBot (EN/RU/UK) і формат дати — **перевірити на живих акаунтах** (`spam.py`: `_FREE_MARKERS`, `_LIMITED_MARKERS`, `_UNTIL`).
