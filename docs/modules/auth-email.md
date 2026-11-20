# Вхід: підтвердження email, відновлення пароля (ADR-053), вхід через Google (ADR-059)

## Реєстрація
1. Користувач заповнює форму → сервер створює користувача **без сесії й без пробного періоду** і шле лист: 6-значний код + кнопка.
2. Сторінка `/verify-email?email=…` — ввести код. Кнопка в листі відкриває `/verify-email?email=…&token=…` і підтверджує сама.
3. Після підтвердження — сесія і пробний період. Лист повторно — не частіше разу на хвилину (на сторінці відлік), до 10 на добу на адресу.

- Вхід із правильним паролем, але без підтвердження → новий лист і перехід на сторінку коду (`EMAIL_NOT_VERIFIED`).
- Непідтверджену адресу можна зареєструвати знову: пароль замінюється, йде новий лист.
- Код діє 30 хв (`EMAIL_CODE_MINUTES`), 5 неправильних спроб — код згорає. На сервері — лише хеші, у Redis.
- Тимчасові скриньки (yopmail, mailinator, temp-mail, 10minutemail…) — відмова `EMAIL_DISPOSABLE`; список — `backend/app/services/mail/disposable.py`.
- Старі користувачі, вхід через Telegram і користувачі з CLI — підтверджувати нічого не треба.

## Відновлення пароля
«Забули пароль?» на сторінці входу → `/forgot-password`: email → лист із кодом і кнопкою → код + новий пароль (кнопка відкриває `/reset-password?email=…&token=…` — лише новий пароль). Після зміни — вхід, інші сесії завершуються, email вважається підтвердженим. На будь-яку адресу відповідь однакова (не видно, хто зареєстрований).

## Пошта (env)
На сервері провайдер блокує поштові сервери Google (SMTP недоступний), тому в проді листи йдуть через **Brevo** по HTTPS:
| Змінна | Що це |
|---|---|
| `BREVO_API_KEY` | ключ API Brevo (`xkeysib-…`); коли задано — SMTP не використовується |
| `MAIL_FROM` | `Telebot <noreply@telebot.my>` — адреса на підтвердженому в Brevo домені |

Запасний варіант — SMTP:
| Змінна | Що це |
|---|---|
| `SMTP_HOST` | `smtp.gmail.com` |
| `SMTP_PORT` | `587` |
| `SMTP_USER` | `telebot.my@gmail.com` |
| `SMTP_PASSWORD` | пароль застосунку Google (16 символів), не пароль від пошти |
| `MAIL_FROM` | `Telebot <telebot.my@gmail.com>` (дефолт) |
| `PUBLIC_URL` | `https://telebot.my` — адреса для кнопок у листах |
| `EMAIL_VERIFICATION` | порожньо = авто (увімкнено, якщо задано `SMTP_HOST`); `false` — аварійно вимкнути |

Без `BREVO_API_KEY` і `SMTP_HOST` у проді підтвердження вимкнене (реєстрація як раніше). Локально без SMTP лист пишеться в лог API.
Ліміт Gmail — близько 500 листів на добу.

**Пароль застосунку Google:** увійти в `telebot.my@gmail.com` → увімкнути двоетапну перевірку (https://myaccount.google.com/signinoptions/two-step-verification) → https://myaccount.google.com/apppasswords → назва «Telebot» → «Створити» → скопіювати 16 символів (без пробілів) у `SMTP_PASSWORD`.

## Вхід через Google (ADR-059)
Кнопка «Продовжити з Google» (Google Identity Services) на `/login` і `/register` (на реєстрації видно завжди, натискається після галочки умов; так само кнопка Telegram) і картка «Google» у налаштуваннях. Кнопка є, лише коли задано `GOOGLE_CLIENT_ID`.
- Google-акаунт уже привʼязаний — вхід. Ні, але є кабінет з тим самим email — Google привʼязується до нього й вхід; непідтверджена реєстрація з цим email підтверджується, а її пароль скидається.
- Новий — реєстрація без пароля, email підтверджений, пробний період. Пароль можна задати через «Забули пароль?».
- Відвʼязати Google (і Telegram) можна, лише коли лишається інший спосіб входу.
- Налаштування Client ID у Google Cloud Console — `deploy/NEW-SERVER.md`, крок 8.

## API
`POST /auth/register` → `TokenResponse` або `{verification_required, email}`; `POST /auth/email/verify` {email, code | token}; `POST /auth/email/resend` {email, language}; `POST /auth/password/forgot` {email, language}; `POST /auth/password/reset` {email, code | token, password}. Коди помилок: `EMAIL_NOT_VERIFIED`, `EMAIL_DISPOSABLE`, `CODE_INVALID`, `CODE_EXPIRED`, `EMAIL_ALREADY_VERIFIED`, `EMAIL_TOO_SOON` {seconds}, `EMAIL_SEND_FAILED`.
Міграція `d6a8c0e2f4b6` (`users.email_verified_at`, старим — дата реєстрації).
Google: `GET /auth/google/config` → {enabled, client_id}; `POST /auth/google` {credential, accept_terms, source}; `POST|DELETE /auth/google/link` {credential}. Коди: `GOOGLE_LOGIN_DISABLED`, `GOOGLE_LOGIN_INVALID`, `GOOGLE_LOGIN_EXPIRED`, `GOOGLE_UNAVAILABLE` (503), `GOOGLE_EMAIL_NOT_VERIFIED`, `GOOGLE_NOT_REGISTERED`, `GOOGLE_ALREADY_LINKED`, `GOOGLE_ONLY_LOGIN`. Міграція `d2a4c6e8f0b3` (`users.google_sub`).
