# Запуск проєкту на новому сервері

Покрокова інструкція: від щойно купленого сервера до робочого сайту з HTTPS і автодеплоєм з GitHub.
Кожна команда — окремим блоком, у тому порядку, в якому їх виконувати. Після кожної написано, що має вийти.
Секретів у файлі немає.

Домен: `telebot.my`. Каталог на сервері: `/opt/tgaibot`. Користувач, від якого працює сервіс: `deploy`.

## Як читати

- `IP_СЕРВЕРА` у командах — **замініть на IP вашого сервера** (видно в панелі провайдера).
- Над кожною командою написано, **де** її виконувати:
  - **Браузер** — сайт (GitHub, реєстратор домену, Telegram);
  - **Mac** — програма Terminal на вашому комп'ютері;
  - **Сервер, root** — консоль сервера в панелі провайдера, одразу після входу;
  - **Сервер, deploy** — та сама консоль після команди `su - deploy` (повернутися в root: `exit`).
- Команди вставляйте **по одній** і чекайте, поки виконається кожна. Виняток — блоки з позначкою «вставте цілим блоком».
- Усі команди `docker compose` — **тільки під `deploy`** і в каталозі `/opt/tgaibot`. Під root вони падають з `unauthorized`.
- Вміст `.env` і токени нікуди не вставляйте: ні в чати, ні в листи.

## Що буде в результаті

На сервері в Docker працюють:

| Сервіс | Що робить |
|---|---|
| `web` | nginx: віддає панель, HTTPS, проксі до API |
| `api` | бекенд панелі |
| `worker` | відправка постів через акаунти Telegram |
| `postgres`, `redis` | база даних і черга задач |
| `backup` | щоденний бекап бази й файлів о 03:00 UTC, зберігаються 14 днів |
| `monitor` | стежить за сервісом і шле вам сповіщення в Telegram |
| `certbot` | сам продовжує сертифікат HTTPS |

Після кожного пушу в `main` GitHub Actions проганяє тести, збирає нові образи і сам оновлює сервер.

---

## Крок 0. Що треба мати

| Що | Навіщо |
|---|---|
| Сервер Ubuntu 24.04, 2 vCPU, 4 ГБ RAM, від 40 ГБ диска, і доступ до його консолі в панелі провайдера | на ньому працює сервіс |
| Вхід до реєстратора домену `telebot.my` (сайт, де купили домен) | направити домен на сервер (крок 5) |
| Вхід на github.com як `aristodem96` | токен для сервера (крок 2) і секрети автодеплою (крок 9) |
| Ключ `~/.ssh/tgaibot_deploy` на Mac | ним GitHub Actions заходить на сервер при автодеплої (крок 9) |
| Менеджер паролів | зберегти `.env` (крок 3) |
| Telegram | боти для входу на сайт, сповіщень і оплати (крок 3, крок 8) |

---

## Крок 1. Підготовка сервера

**Де:** Сервер, root. **Вставте цілим блоком** (від `bash` до `SETUP` включно):
```sh
bash <<'SETUP'
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq ca-certificates curl ufw fail2ban unattended-upgrades git
command -v docker >/dev/null || curl -fsSL https://get.docker.com | sh
id deploy >/dev/null 2>&1 || adduser --disabled-password --gecos "" deploy
usermod -aG docker deploy
install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
touch /home/deploy/.ssh/authorized_keys
while read -r key; do grep -qxF "$key" /home/deploy/.ssh/authorized_keys || echo "$key" >> /home/deploy/.ssh/authorized_keys; done <<'EOF'
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKxHwZh4BwPfgSTGMEgcnv7szA2FLyIBos7TycwcL9rE deploy@tgaibot
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHkcrMaXzXUWO+k+AearxT6TDMYH64n0iuu2XJkEN0xe tgaibot-admin
EOF
chown deploy:deploy /home/deploy/.ssh/authorized_keys; chmod 600 /home/deploy/.ssh/authorized_keys
install -d -m 750 -o deploy -g deploy /opt/tgaibot
ufw default deny incoming; ufw default allow outgoing
ufw allow 22/tcp; ufw allow 80/tcp; ufw allow 443/tcp; ufw --force enable
systemctl enable --now fail2ban
dpkg-reconfigure -f noninteractive unattended-upgrades
docker compose version && ufw status | head -8 && echo READY
SETUP
```

Що робить блок:
- ставить Docker, фаєрвол, захист від підбору пароля (`fail2ban`) і автоматичні оновлення безпеки;
- створює користувача `deploy`, від якого працює сервіс;
- додає два публічні SSH-ключі: `deploy@tgaibot` (ним заходить GitHub при автодеплої) і `tgaibot-admin` (ваш);
- створює каталог `/opt/tgaibot`;
- відкриває назовні лише порти 22 (SSH), 80 і 443 (сайт).

**Має вийти:** в кінці версія Docker Compose, `Status: active` і слово `READY`.
Блок можна запускати повторно: нічого не зламає і не задвоїть. Обгортка `bash <<'SETUP' … SETUP` потрібна, щоб при помилці
зупинився лише блок, а не закрилася вся консоль.

Якщо ключі на Mac інші (ви створювали нові), підставте в блок їхні публічні частини: на Mac `cat ~/.ssh/tgaibot_deploy.pub`.

---

## Крок 2. Файли проєкту і доступ до образів

### 2.1. Створити токен GitHub

**Що це.** Репозиторій і образи сервісу приватні. Щоб сервер міг їх завантажити, потрібен пароль доступу до GitHub — це і є токен
(Personal access token). Він потрібен один раз, у цьому кроці.

**Де:** Браузер, ви залогінені на GitHub як `aristodem96`.
1. Відкрийте посилання (потрібні права в ньому вже відмічені):
   `https://github.com/settings/tokens/new?scopes=repo,read:packages&description=tgaibot-server`
   Вручну те саме: аватар справа вгорі → Settings → внизу зліва Developer settings → Personal access tokens →
   Tokens (classic) → Generate new token → Generate new token (classic).
2. Expiration: `7 days`. Перевірте, що відмічено `repo` і `read:packages`.
3. Внизу **Generate token**. Скопіюйте рядок `ghp_…` одразу: другий раз GitHub його не покаже.

### 2.2. Завантажити файли і увійти в реєстр образів

**Де:** Сервер. Станьте `deploy`:
```sh
su - deploy
```
```sh
cd /opt/tgaibot
```
Ця команда чекає на токен:
```sh
read -rs T; echo
```
Курсор стоїть на новому рядку. Вставте токен `ghp_…` (на екрані його не видно, так і має бути) і натисніть Enter.

Завантажити з GitHub файл запуску сервісу і скрипт сертифіката:
```sh
for f in docker-compose.prod.yml init-letsencrypt.sh; do curl -fsSL -H "Authorization: token $T" -H "Accept: application/vnd.github.raw" "https://api.github.com/repos/aristodem96/TelegramAIBot/contents/deploy/$f" -o "$f"; done; chmod +x init-letsencrypt.sh; ls -l
```
**Має вийти:** у списку `docker-compose.prod.yml` і `init-letsencrypt.sh`, обидва не нульового розміру.

Увійти в реєстр образів (запам'ятовується на сервері назавжди):
```sh
echo "$T" | docker login ghcr.io -u aristodem96 --password-stdin; unset T
```
**Має вийти:** `Login Succeeded`.

---

## Крок 3. Файл налаштувань `.env`

`.env` — усі налаштування й секрети сервісу. Лежить тільки на сервері (`/opt/tgaibot/.env`) і у вашому менеджері паролів, у git — ніколи.

### 3.1. Створити файл

**Де:** Сервер, deploy. Блок нижче — це `deploy/.env.prod.example` з тими самими коментарями. Він сам вписує домен і реєстр і
генерує три секрети (пароль бази, ключ шифрування сесій, ключ входу). **Вставте цілим блоком:**
```sh
cd /opt/tgaibot && cat > .env <<EOF
# Copy to deploy/.env on the server (never to git). Secrets are generated once and kept in a password manager:
# losing SESSION_ENCRYPTION_KEY makes every stored Telegram session unreadable.

# --- stack ---
DOMAIN=telebot.my
REGISTRY=ghcr.io/aristodem96
TAG=latest
POSTGRES_PASSWORD=$(openssl rand -hex 24)

# --- backend (the names are those of ../.env.example) ---
LOG_LEVEL=INFO
# Generate (needs the cryptography package): python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
SESSION_ENCRYPTION_KEY=$(openssl rand 32 | base64 | tr '+/' '-_')
# Generate: openssl rand -hex 32
JWT_SECRET=$(openssl rand -hex 32)
# The panel and the API share one origin behind nginx: no cross-origin calls.
CORS_ORIGINS=[]

TG_DEFAULT_API_ID=
TG_DEFAULT_API_HASH=

ANTHROPIC_API_KEY=
AI_MODEL=claude-haiku-5-5

# CryptoBot (@CryptoBot -> Crypto Pay -> Create App). testnet first, then false with the mainnet token.
CRYPTOBOT_TOKEN=
CRYPTOBOT_TESTNET=true
# Payou (ADR-057): card payments in UAH / RUB. Payou cabinet: merchant ID, password (signs payment links and status
# requests) and secret word (signs the webhook). Handler URL in the cabinet: https://<domain>/api/v1/billing/webhook/payou,
# success / fail: https://<domain>/billing?payment=success / ?payment=failed. Card prices are set per plan in the admin area.
PAYOU_MERCHANT_ID=
PAYOU_PASSWORD=
PAYOU_SECRET=
# PAYOU_METHODS=Insi_MoneyUAH,card_ru_rand_card,card_ru_rand_tg,card_ru_rand_sbp,MoneyRUB_prm_qr

BILLING_ENFORCE=true

# --- e-mail (ADR-053): confirmation of registrations and password reset. Without a mail service confirmation is off. ---
# Brevo over HTTPS (used when set; the provider of the first server blocks SMTP to Google): https://app.brevo.com ->
# account menu -> "SMTP & API" -> "API Keys" -> "Generate a new API key". The domain of MAIL_FROM must be authenticated
# in Brevo ("Senders, Domains & Dedicated IPs" -> "Domains"), its DNS records added at the domain registrar.
BREVO_API_KEY=
MAIL_FROM=Telebot <noreply@telebot.my>
# Or SMTP:
# SMTP_PASSWORD is a Google *app password* (16 chars), not the mailbox password: sign in to telebot.my@gmail.com,
# turn on 2-step verification (https://myaccount.google.com/signinoptions/two-step-verification), then
# https://myaccount.google.com/apppasswords -> name "Telebot" -> Create -> copy the 16 characters without spaces.
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=telebot.my@gmail.com
SMTP_PASSWORD=
PUBLIC_URL=https://telebot.my

# --- log in with Telegram (ADR-030): the bot's domain is set in @BotFather (/setdomain panel.example.com) ---
TELEGRAM_LOGIN_BOT_TOKEN=
TELEGRAM_LOGIN_BOT_USERNAME=

# --- log in with Google (ADR-059): OAuth client id from Google Cloud Console (no secret); empty = no Google button ---
GOOGLE_CLIENT_ID=

# --- monitoring: alerts to the owner in Telegram ---
# Create a bot in @BotFather, press Start in it, then get your chat id from https://api.telegram.org/bot<token>/getUpdates
ALERT_BOT_TOKEN=
ALERT_CHAT_ID=

# --- backups (daily; kept 14 days in the \`backups\` volume) ---
BACKUP_HOUR=3
BACKUP_KEEP_DAYS=14
# Optional copy to S3-compatible storage (Backblaze B2, Hetzner, ...). Leave empty to keep backups on the server only.
BACKUP_RCLONE_DEST=
# RCLONE_CONFIG_S3_TYPE=s3
# RCLONE_CONFIG_S3_PROVIDER=Other
# RCLONE_CONFIG_S3_ENDPOINT=https://s3.example.com
# RCLONE_CONFIG_S3_ACCESS_KEY_ID=
# RCLONE_CONFIG_S3_SECRET_ACCESS_KEY=
EOF
chmod 600 .env && grep -c '^[A-Z_]*=' .env
```
**Має вийти:** `22` (кількість налаштувань).

**Увага:** цей блок перезаписує `.env` і генерує нові секрети. Запускайте його **лише один раз, до першого запуску сервісу**
(крок 6). Після запуску база вже створена з паролем `POSTGRES_PASSWORD`, і з новим паролем сервіс до неї не підключиться.

### 3.2. Заповнити решту полів

Відкрити файл:
```sh
nano .env
```
Стрілками дійдіть до рядка і впишіть значення після `=`. Зберегти: Ctrl+O, потім Enter. Вийти: Ctrl+X.

| Поле | Що це | Значення / де взяти |
|---|---|---|
| `DOMAIN` | домен сайту | `telebot.my` (уже вписано) |
| `REGISTRY` | звідки сервер завантажує образи сервісу: `ghcr.io` — сховище образів GitHub, `aristodem96` — ваш логін. Туди їх кладе GitHub Actions після кожного пушу в `main` | `ghcr.io/aristodem96` (уже вписано), не міняти |
| `TAG` | версія образів; автодеплой сам вписує сюди номер коміту | `latest` (уже вписано) |
| `POSTGRES_PASSWORD` | пароль бази даних | згенеровано; не міняти після першого запуску |
| `SESSION_ENCRYPTION_KEY` | ключ, яким зашифровані сесії акаунтів Telegram у базі | згенеровано; без нього підключені акаунти не відновити |
| `JWT_SECRET` | ключ входу в панель | згенеровано; якщо змінити, усім доведеться увійти заново |
| `TG_DEFAULT_API_ID`, `TG_DEFAULT_API_HASH` | дані застосунку Telegram; **без них акаунти не підключаються** | https://my.telegram.org → увійти номером телефону → API development tools → `App api_id` і `App api_hash` |
| `ANTHROPIC_API_KEY` | ключ для генерації постів через AI | https://console.anthropic.com/settings/keys → Create Key → `sk-ant-…` |
| `CRYPTOBOT_TOKEN` | прийом оплат криптою | тест: @CryptoTestnetBot → Crypto Pay → Create App → API Token, і `CRYPTOBOT_TESTNET=true`. Справжні гроші: @CryptoBot, і `CRYPTOBOT_TESTNET=false` |
| `PAYOU_MERCHANT_ID`, `PAYOU_PASSWORD`, `PAYOU_SECRET` | оплата карткою в гривнях і рублях (ADR-057) | кабінет Payou: ID мерчанта, пароль мерчанта і секретне слово (у FAQ Payou — «Де взяти пароль мерчанта»). Без усіх трьох оплата карткою просто не показується. Ціни карткою — в Адмінка → Налаштування → тарифи |
| `TELEGRAM_LOGIN_BOT_TOKEN` | бот для входу на сайт через Telegram | @BotFather → `/mybots` → ваш бот → API Token (новий бот: `/newbot`) |
| `TELEGRAM_LOGIN_BOT_USERNAME` | ім'я цього бота | без `@`, як у @BotFather → `/mybots` |
| `GOOGLE_CLIENT_ID` | кнопка «Продовжити з Google» на вході й реєстрації (ADR-059); порожньо — кнопки немає | https://console.cloud.google.com/auth/clients → Create client → Web application; Authorized JavaScript origins: `https://telebot.my`. Значення виду `123…-abc.apps.googleusercontent.com`. Client secret не потрібен. Покроково — крок 8 |
| `ALERT_BOT_TOKEN` | бот, який шле вам сповіщення про збої | можна той самий токен, що вище |
| `ALERT_CHAT_ID` | ваш чат з цим ботом | натисніть Start у боті, відкрийте у браузері `https://api.telegram.org/bot<ТОКЕН>/getUpdates`, візьміть число з `"chat":{"id":…}` |
| `BACKUP_RCLONE_DEST` і `RCLONE_*` | копія бекапів поза сервером (Backblaze B2, Hetzner Storage тощо) | порожньо = бекапи лише на сервері; налаштування — `deploy/README.md` |

Сервіс запускається і з порожніми `TG_…`, `ANTHROPIC_…`, `CRYPTOBOT_…`, `TELEGRAM_LOGIN_…`, `ALERT_…`: відповідні функції просто не
працюватимуть. Якщо заповнюєте їх після кроку 6, потім застосуйте:
```sh
docker compose -f docker-compose.prod.yml up -d
```

### 3.3. Перевірити і зберегти

Перевірка без показу значень:
```sh
grep -E '^(DOMAIN|REGISTRY|TAG|POSTGRES_PASSWORD|SESSION_ENCRYPTION_KEY|JWT_SECRET)=.' .env | cut -d= -f1
```
**Має вийти:** шість назв. Якої немає — та порожня.

**Збережіть вміст `.env` у менеджер паролів** (`nano .env`, виділити, скопіювати, Ctrl+X). Якщо сервер зникне, без цього файлу
сесії акаунтів з бекапу не розшифрувати.

---

## Крок 4. Завантажити образи

**Де:** Сервер, deploy, `/opt/tgaibot`.
```sh
docker compose -f docker-compose.prod.yml pull
```
**Має вийти:** рядки `Pulled`, без `unauthorized` і `error`.

---

## Крок 5. Направити домен на сервер

**Де:** Браузер, панель DNS у реєстратора домену. Два записи типу **A**, обидва зі значенням `IP_СЕРВЕРА` і TTL `300`:
- ім'я `@` — сам домен `telebot.my`;
- ім'я `www` — `www.telebot.my`: сервер перекидає його на `telebot.my`, а сертифікат з кроку 6 покриє обидві адреси.
Якщо запис `@` уже є зі старим IP — змініть його значення.

**Де:** Сервер, deploy. Перевіряйте раз на хвилину:
```sh
getent hosts telebot.my
```
**Має вийти:** `IP_СЕРВЕРА telebot.my`. Поки там порожньо або інший IP — далі не йдіть: сертифікат не видасться.

---

## Крок 6. Сертифікат HTTPS і запуск

Пробний прогін на тестовому сервері Let's Encrypt (він не обмежує кількість спроб, тож помилки тут нічого не зіпсують):
```sh
./init-letsencrypt.sh telebot.my@gmail.com --staging
```
**Має вийти:** в кінці `Done: https://telebot.my`. Тоді справжній сертифікат:
```sh
./init-letsencrypt.sh telebot.my@gmail.com
```
**Має вийти:** `Done: https://telebot.my`. Скрипт сам запускає весь сервіс.

Перевірка:
```sh
curl -s https://telebot.my/health
```
**Має вийти:** `{"status":"ok"}`.
```sh
docker compose -f docker-compose.prod.yml ps
```
**Має вийти:** усі сервіси `running` або `healthy`; `migrate` — `exited (0)`, так і має бути (він лише оновлює схему бази).

---

## Крок 7. Власник сайту

**Де:** Сервер, deploy, `/opt/tgaibot`.
```sh
docker compose -f docker-compose.prod.yml run --rm api python -m app.cli user create --email telebot.my@gmail.com --role owner
```
Спитає пароль для входу в панель (символів не видно). **Має вийти:** `Created user #1 telebot.my@gmail.com (owner)`.

Тариф Business на 10 років (число після `plan` — номер користувача з попереднього виводу):
```sh
docker compose -f docker-compose.prod.yml run --rm api python -m app.cli user plan 1 --plan business --days 3650
```

Тепер увійдіть на https://telebot.my цим email і паролем.

---

## Крок 8. Telegram-боти на домені

- **Вхід через Telegram.** @BotFather → `/setdomain` → ваш бот (з `TELEGRAM_LOGIN_BOT_USERNAME`) → `telebot.my`.
  Без цього кнопка «Увійти через Telegram» не працює.
- **Вхід через Google** (ADR-059), один раз, ~10 хвилин, потрібен лише Google-акаунт власника:
  1. https://console.cloud.google.com → угорі «Select a project» → **New project** (назва, напр. `Telebot`) → Create.
  2. https://console.cloud.google.com/auth/overview → **Get started**: назва застосунку `Telebot`, пошта підтримки — ваша;
     Audience — **External**; контактна пошта — ваша → Create.
  3. https://console.cloud.google.com/auth/branding → Authorized domains: `telebot.my`; посилання на головну
     `https://telebot.my`, на політику конфіденційності `https://telebot.my/privacy`, на умови `https://telebot.my/terms` → Save.
  4. https://console.cloud.google.com/auth/audience → **Publish app** (In production). Перевірка Google не потрібна:
     ми просимо лише ім'я й email (`openid email profile`).
  5. https://console.cloud.google.com/auth/clients → **Create client** → Application type **Web application**,
     Authorized JavaScript origins: `https://telebot.my` (для перевірки локально ще `http://localhost:5173` і `http://localhost`).
     Redirect URIs не потрібні → Create.
  6. Скопіюйте **Client ID** (`…apps.googleusercontent.com`) у `.env` як `GOOGLE_CLIENT_ID=`, потім
     `docker compose -f docker-compose.prod.yml up -d api`. Client secret не потрібен і нікуди не вписується.
- **Оплата.** У тому боті, де брали `CRYPTOBOT_TOKEN` (@CryptoTestnetBot або @CryptoBot): Crypto Pay → My Apps → ваш застосунок →
  Webhooks → `https://telebot.my/api/v1/billing/webhook/cryptobot`. Без цього оплати не зараховуються.
- **Оплата карткою (Payou).** У кабінеті Payou: URL обробника `https://telebot.my/api/v1/billing/webhook/payou`, успішна оплата
  `https://telebot.my/billing?payment=success`, неуспішна `https://telebot.my/billing?payment=failed`.

---

## Крок 9. Автодеплой з GitHub

GitHub Actions після кожного пушу в `main` заходить на сервер по SSH і оновлює сервіс. Для цього йому потрібні адреса сервера,
ключ і відбиток сервера — їх зберігають у секретах репозиторію.

### 9.1. Відбиток сервера

**Де:** Сервер, deploy (замініть `IP_СЕРВЕРА`):
```sh
ssh-keyscan -t ed25519 IP_СЕРВЕРА 2>/dev/null
```
**Має вийти:** один рядок `IP_СЕРВЕРА ssh-ed25519 AAAA…`. Якщо порожньо — те саме іншим способом:
```sh
echo "IP_СЕРВЕРА $(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)"
```
Скопіюйте рядок повністю. Він не секретний (це публічний ключ сервера); за ним GitHub перевіряє, що підключається саме до вашого сервера.

### 9.2. Секрети в GitHub

**Де:** Браузер → https://github.com/aristodem96/TelegramAIBot/settings/secrets/actions
Секрет, який уже є: олівець праворуч (Update) → вставити значення → Update secret. GitHub не показує старі значення, лише дає перезаписати.
Секрету немає: **New repository secret** → назва → значення → Add secret.

Вкладка **Secrets**:

| Назва | Значення |
|---|---|
| `VPS_HOST` | `IP_СЕРВЕРА` |
| `VPS_KNOWN_HOSTS` | рядок з 9.1 |
| `VPS_USER` | `deploy` |
| `VPS_DEPLOY_PATH` | `/opt/tgaibot` |
| `VPS_SSH_KEY` | приватний ключ `~/.ssh/tgaibot_deploy` з Mac, увесь текст від `-----BEGIN OPENSSH PRIVATE KEY-----` до `-----END OPENSSH PRIVATE KEY-----` включно |

Скопіювати `VPS_SSH_KEY` у буфер обміну, не показуючи на екрані — **Де:** Mac:
```sh
pbcopy < ~/.ssh/tgaibot_deploy
```

Вкладка **Variables** (поруч із Secrets):

| Назва | Значення |
|---|---|
| `DOMAIN` | `telebot.my` |

Поки змінної `DOMAIN` немає, автодеплой вимкнений: тести й збірка образів ідуть, а на сервер нічого не відправляється.

### 9.3. Перевірка

**Де:** Браузер → https://github.com/aristodem96/TelegramAIBot/actions → останній прогін → **Re-run all jobs**.
**Має вийти:** усі jobs зелені, зокрема `deploy`. Якщо в середовищі `production` увімкнене ручне підтвердження:
Review deployments → Approve.

### Якщо ключа `tgaibot_deploy` на Mac немає

**Де:** Mac. Створити новий:
```sh
ssh-keygen -t ed25519 -N "" -C deploy@tgaibot -f ~/.ssh/tgaibot_deploy
```
```sh
cat ~/.ssh/tgaibot_deploy.pub
```
**Де:** Сервер, root. Додайте виведений рядок (вставте свій між лапками):
```sh
echo 'ssh-ed25519 AAAA… deploy@tgaibot' >> /home/deploy/.ssh/authorized_keys
```
Потім вставте новий приватний ключ у `VPS_SSH_KEY` (9.2) і замініть рядок `deploy@tgaibot` у блоці кроку 1 цього файлу.

---

## Крок 10. Перевірка

- https://telebot.my відкривається з замком; `http://telebot.my` перекидає на `https://`.
- Вхід у панель; Адмінка → Огляд: воркер «працює».
- Бекап (**Де:** Сервер, deploy, `/opt/tgaibot`):
  ```sh
  docker compose -f docker-compose.prod.yml run --rm backup once
  ```
  **Має вийти:** `backup … done`; у Telegram приходить сповіщення (якщо заповнені `ALERT_…`).
  Одразу після старту може прийти хибне «worker has not reported» — зникає за ~10 с.

---

## Крок 11. Безпека

Вийти з `deploy` у root:
```sh
exit
```
Заборонити вхід по SSH за паролем (лише ключі; консоль провайдера працює й далі):
```sh
echo 'PasswordAuthentication no' > /etc/ssh/sshd_config.d/00-no-password.conf && systemctl restart ssh
```
Новий пароль root (провайдер міг надіслати його листом або показати в панелі):
```sh
passwd
```
Видаліть токен з кроку 2: **Де:** Браузер → https://github.com/settings/tokens → `tgaibot-server` → Delete.
Вхід у реєстр уже збережено на сервері, а автодеплой користується власним токеном GitHub.

---

## Щоденна робота

Усе — **Де:** Сервер, deploy, `cd /opt/tgaibot`.

| Задача | Команда |
|---|---|
| Стан сервісів | `docker compose -f docker-compose.prod.yml ps` |
| Логи | `docker compose -f docker-compose.prod.yml logs --tail=100 api worker` |
| Застосувати зміни в `.env` | `docker compose -f docker-compose.prod.yml up -d` |
| Бекап зараз | `docker compose -f docker-compose.prod.yml run --rm backup once` |
| Список бекапів | `docker compose -f docker-compose.prod.yml run --rm --entrypoint ls backup -l /backups` |
| Видати тариф користувачу | `docker compose -f docker-compose.prod.yml run --rm api python -m app.cli user plan <номер> --plan business --days 30` |
| Оновлення коду | само: пуш у `main` → GitHub Actions |

**Ніколи** не запускайте `docker compose … down -v`: прапор `-v` видаляє томи разом з базою і бекапами.

---

## Якщо щось пішло не так

| Симптом | Причина й що робити |
|---|---|
| Консоль закривається після будь-якої помилки | у ній увімкнено `set -eu` (блок вставлено без обгортки `bash <<'SETUP'`): виконайте `set +eu` або перезайдіть |
| `curl: (22) … 401` або `404` у кроці 2.2 | токен введено неправильно, протермінований або без права `repo`: створіть новий (2.1) і повторіть з `read -rs T` |
| `unauthorized` при `docker compose pull/up` | команда під root або без входу в реєстр: `su - deploy`, повторіть крок 2.2 |
| `unable to prepare context: path "/opt/backend" not found` | те саме: образів немає, Compose пробує збирати їх сам. Виправте вхід у реєстр |
| Сертифікат не видається | DNS ще показує не той IP (`getent hosts telebot.my`) або закритий порт 80 (під root: `ufw status`) |
| `api` не стартує, у логах `password authentication failed` | `POSTGRES_PASSWORD` у `.env` змінено після першого запуску; поверніть той, з яким створювалася база |
| Акаунти не підключаються | порожні `TG_DEFAULT_API_ID` / `TG_DEFAULT_API_HASH` (крок 3.2) |
| Кнопка «Увійти через Telegram» не працює | не зроблено `/setdomain` (крок 8) або порожні `TELEGRAM_LOGIN_BOT_…` |
| Оплата не зараховується | не вказано вебхук у CryptoBot (крок 8) |
| Job `deploy` червоний, `Host key verification failed` | неправильний `VPS_KNOWN_HOSTS` (9.1) |
| Job `deploy` червоний, `Permission denied (publickey)` | `VPS_SSH_KEY` не той або вставлений не повністю; на сервері немає відповідного публічного ключа |
| Job `deploy` пропущений (сірий) | немає змінної `DOMAIN` на вкладці Variables (9.2) |
