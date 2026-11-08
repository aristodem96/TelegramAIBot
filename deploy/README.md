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

## Оновлення
CI (`.github/workflows/ci.yml`) збирає образи `tgaibot-api` і `tgaibot-web`, пушить у GHCR із тегом коміту та по SSH виконує на сервері:
```sh
TAG=<sha> docker compose -f docker-compose.prod.yml pull
TAG=<sha> docker compose -f docker-compose.prod.yml up -d
```
Міграції виконує одноразовий сервіс `migrate` до старту `api` і `worker`. Відкат — той самий запуск зі старим тегом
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
- У проді `/docs` і `/openapi.json` вимкнені, cookie оновлення — `Secure`, `Content-Security-Policy` забороняє чужі скрипти.
- Telegram Login (віджет з telegram.org) потребує дозволу в CSP (`script-src`, `frame-src`) — додається разом з увімкненням входу.
