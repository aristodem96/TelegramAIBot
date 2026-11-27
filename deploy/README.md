# Деплой на VPS

Один сервер, Docker Compose (ADR-011, ADR-029). Усе нижче виконується в каталозі `deploy/` на сервері.

## Що потрібно
- VPS з Linux (2 vCPU / 2–4 GB RAM досить для старту), Docker і плагін Compose v2.
- Домен з A-записом на IP сервера; порти 80 і 443 відкриті (більше назовні нічого не слухає: БД і Redis без портів).
- Ключі: `SESSION_ENCRYPTION_KEY`, `JWT_SECRET`, `TG_DEFAULT_API_ID/HASH`, `ANTHROPIC_API_KEY`, токен CryptoBot (див. `.env.prod.example`).

## Перший запуск
```sh
cp .env.prod.example .env      # заповнити; .env не потрапляє в git
./init-letsencrypt.sh you@example.com --staging   # перевірка без ліміту Let's Encrypt
./init-letsencrypt.sh you@example.com             # справжній сертифікат
```
Скрипт ставить тимчасовий сертифікат, піднімає стек, отримує справжній і перезавантажує nginx. Далі certbot сам оновлює сертифікат
(двічі на добу перевіряє), а nginx перечитує його кожні 6 годин.

Перший користувач-власник (пароль питає в терміналі, пробний період і тарифи створюються самі):
```sh
docker compose -f docker-compose.prod.yml run --rm api python -m app.cli user create --email you@example.com --role owner
```

## Оновлення (GitHub Actions)
`.github/workflows/ci.yml`: на кожен push і PR — тести бекенду (Postgres + Redis, пропущений тест = помилка) і фронтенду; на `main` після зелених тестів — збірка образів
`tgaibot-api` і `tgaibot-web`, пуш у GHCR (теги: sha коміту і `latest`) та деплой по SSH: копіюється `docker-compose.prod.yml`, у `.env` на сервері ставиться `TAG=<sha>`,
`docker compose pull && up -d`, потім перевірка `https://DOMAIN/health`.

Веб-образ має пререндерені публічні сторінки (SEO, `docs/modules/seo.md`) і сам несе конфіг nginx (`default.conf.template`, `security_headers.conf`, `public_page.conf`): окремо викладати конфіг на сервер і робити `nginx -t` / `reload` не треба,
контейнер `web` піднімається з новим образом. Тарифи в HTML збірка бере з `https://DOMAIN/api/v1/billing/plans` (змінна `DOMAIN`); без неї чи якщо сайт не відповів — зі знімка `frontend/scripts/plans.fallback.json`.

Налаштування репозиторію (Settings → Secrets and variables → Actions):
| Назва | Тип | Що |
|---|---|---|
| `VPS_HOST`, `VPS_USER` | secret | адреса сервера і користувач (у групі `docker`) |
| `VPS_SSH_KEY` | secret | приватний ключ лише для деплою (`ssh-keygen -t ed25519`, публічний — у `~/.ssh/authorized_keys` на сервері) |
| `VPS_KNOWN_HOSTS` | secret | вивід `ssh-keyscan -t ed25519 <host>` (прив'язка до сервера) |
| `VPS_DEPLOY_PATH` | secret | каталог на сервері з `.env`, напр. `/opt/tgaibot` |
| `DOMAIN` | variable | домен панелі (для перевірки після деплою) |

Один раз на сервері: `docker login ghcr.io` з токеном (PAT з `read:packages`) або зробити пакети публічними; покласти `.env` і `init-letsencrypt.sh` у `VPS_DEPLOY_PATH`.
Для ручного підтвердження кожного деплою додайте в середовищі `production` (Settings → Environments) обов'язкових рецензентів.
Міграції виконує одноразовий сервіс `migrate` до старту `api` і `worker`. Відкат — поставити в `.env` старий `TAG` і `docker compose up -d`
(міграції лише додають, тож старий код працює на новій схемі; нову схему назад не відкочуємо без окремого рішення).

## Що де лежить
| Дані | Volume | Примітка |
|---|---|---|
| БД | `pgdata` | сесії акаунтів зашифровані `SESSION_ENCRYPTION_KEY` |
| Завантажені медіа | `media` | спільний для `api` і `worker` |
| Redis (черга, блокування) | `redisdata` | |
| Сертифікати | `certs` | |

## Безпека
- Назовні відкриті лише 80/443 (nginx). `api` приймає заголовок `X-Forwarded-For` тільки від nginx, який його **перезаписує** адресою клієнта,
  тому журнал дій і ліміти спроб бачать справжню адресу.
- У проді `/docs` і `/openapi.json` вимкнені, cookie оновлення — `Secure`, `Content-Security-Policy` забороняє чужі скрипти. `connect-src` дозволяє, крім свого домену, лише Telegram OAuth і `tgpb.smart-glocal.com` (токенізація картки для покупки Premium, ADR-045).
- Telegram Login (віджет з telegram.org) потребує дозволу в CSP (`script-src`, `frame-src`) — додається разом з увімкненням входу.
- Кнопка Google (ADR-059) — `accounts.google.com/gsi/` у `script-src`, `style-src`, `frame-src`, `connect-src` (уже в `nginx/security_headers.conf`).

## Бекапи
Сервіс `backup` щодоби о `BACKUP_HOUR` (UTC, 3) робить `pg_dump` (формат custom) і архів медіа у volume `backups`, зберігає `BACKUP_KEEP_DAYS` (14) днів.
Якщо задано `BACKUP_RCLONE_DEST` (+ змінні `RCLONE_CONFIG_S3_*` для вашого сховища), кожна нова пара копіюється ще й туди — це єдине, що рятує від втрати самого сервера.
Файл `/backups/last_success` оновлюється лише коли все вдалося; його вік стежить `monitor`.
```sh
docker compose -f docker-compose.prod.yml run --rm backup once          # зробити бекап зараз
docker compose -f docker-compose.prod.yml run --rm --entrypoint ls backup -l /backups
```
Відновлення БД (на зупинених `api` і `worker`; перевірено на копії):
```sh
docker compose -f docker-compose.prod.yml stop api worker monitor
docker compose -f docker-compose.prod.yml run --rm --entrypoint cat backup /backups/db-<час>.dump \
  | docker compose -f docker-compose.prod.yml exec -T postgres pg_restore -U tgaibot -d tgaibot --clean --if-exists
docker compose -f docker-compose.prod.yml up -d
```
Медіа: `tar -xzf media-<час>.tar.gz -C /app/data/media` у контейнері `api`. Ключ `SESSION_ENCRYPTION_KEY` бекап БД не містить — зберігайте його окремо
(без нього сесії акаунтів у відновленій БД нечитабельні).

## Моніторинг і логи
- Логи: усі контейнери пишуть у `json-file` з ротацією (5 × 20 MB); `docker compose -f docker-compose.prod.yml logs -f api worker`.
- `GET /health` (БД) — для зовнішнього аптайм-сервісу; назовні віддається nginx.
- Сервіс `monitor` раз на хвилину перевіряє: `api` (/health), Redis, воркер (heartbeat arq), довжину черги (> 500), прострочені відправки (≥ 5 понад 10 хв), вік останнього
  бекапу (> 36 год), заповненість диска (≥ 90%). Про кожну зміну пише власнику в Telegram (🔴 почалося, 🟢 минулося, нагадування кожні 6 год, поки триває).
  Потрібні `ALERT_BOT_TOKEN` і `ALERT_CHAT_ID`; без них зміни лише в лозі `monitor`. Пороги — `MONITOR_*` у `.env`. Монітор також стежить за пам'яттю, навантаженням і прогнозом заповнення диска й пише «пора планувати більший сервер» (ADR-047); це видно у вкладці адмінки «Сервер».
- У панелі: «Адмінка → Огляд» (воркер, черга, прострочені відправки, відкриті проблеми).

## Кілька процесів воркера (ADR-068)
Коли «Сервер» в адмінці чи монітор показують, що воркеру тісно (одне ядро процесора на всі акаунти), акаунти можна розподілити між кількома процесами:
1. Postgres дозволяє 100 з'єднань, а кожен процес воркера бере до 30 (`DB_POOL_SIZE` + `DB_MAX_OVERFLOW`), API — 2 × 30. Для 2 процесів додайте сервісу `postgres` у `docker-compose.prod.yml`
   `command: ["postgres", "-c", "max_connections=200"]` (або зменште `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` у `.env`).
2. У `.env` — `WORKER_SHARDS=2` (не більше, ніж ядер у сервера), потім `docker compose -f docker-compose.prod.yml up -d`.
Акаунти розподіляються самі (`id % N`); в адмінці «Воркер» покаже кількість процесів і скільки з них відповідає. Повернути один процес — `WORKER_SHARDS=1` і `up -d`.

