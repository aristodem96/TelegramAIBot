# Запуск у світ: GitHub → сервер → домен → HTTPS

Покроковий план. Кроки 1–3 і 10–11 робите ви (потрібні ваші акаунти й гроші), решта — команди, які можна виконати за 30–40 хвилин. Докладно про сам стек — `deploy/README.md`.

## 1. GitHub
1. Створіть **порожній приватний** репозиторій (без README і .gitignore), напр. `tgaibot`. Приватний — бо в документації є внутрішні рішення; відкрити можна будь-коли.
2. У проєкті:
   ```sh
   git remote add origin git@github.com:<ви>/tgaibot.git     # або https://github.com/<ви>/tgaibot.git
   git push -u origin main
   ```
   Історію перевірено: у ній немає токенів, ключів, `.env` і `.session` (вони в `.gitignore`).
3. Після першого пушу відкрийте вкладку **Actions**: запуститься CI (тести). Крок `deploy` пропускається, доки не задана змінна `DOMAIN` (крок 8): тести й збірка образів у GHCR працюють уже зараз.

## 2. Сервер (VPS)
Підійде будь-який Linux-VPS у країні, де ви не плануєте проблем з оплатою (Hetzner, DigitalOcean, Contabo …): **Ubuntu 24.04, 2 vCPU, 4 GB RAM, 40+ GB диска** (≈ 5–8 $ на місяць). Дайте йому публічний IPv4 і додайте свій SSH-ключ під час створення.

## 3. Домен і DNS
Купіть домен (або піддомен існуючого) і створіть **A-запис** `panel.example.com → IP сервера`. Перевірте: `dig +short panel.example.com` повертає IP (поширення до години).

## 4. Підготовка сервера (один раз)
Окремий ключ тільки для деплою (на вашому комп'ютері):
```sh
ssh-keygen -t ed25519 -f ~/.ssh/tgaibot_deploy -C "deploy@tgaibot" -N ""
```
На сервері від root:
```sh
scp deploy/bootstrap-server.sh root@<IP>:/root/
ssh root@<IP> 'sh /root/bootstrap-server.sh "'"$(cat ~/.ssh/tgaibot_deploy.pub)"'"'
```
Створюються: Docker, користувач `deploy`, каталог `/opt/tgaibot`, фаєрвол (22/80/443), fail2ban, автооновлення безпеки. Перевірте вхід: `ssh -i ~/.ssh/tgaibot_deploy deploy@<IP>`.
Коли ваш ключ працює, вимкніть вхід за паролем: `PasswordAuthentication no` у `/etc/ssh/sshd_config.d/…` і `systemctl reload ssh`.

## 5. Конфіг на сервері
```sh
scp -i ~/.ssh/tgaibot_deploy deploy/.env.prod.example deploy/docker-compose.prod.yml deploy/init-letsencrypt.sh deploy@<IP>:/opt/tgaibot/
ssh -i ~/.ssh/tgaibot_deploy deploy@<IP>
cd /opt/tgaibot && mv .env.prod.example .env && chmod 600 .env && nano .env
```
Заповніть у `.env`: `DOMAIN`, `REGISTRY` (`ghcr.io/<ваш-github-логін-малими>`), `POSTGRES_PASSWORD` (довгий випадковий), `SESSION_ENCRYPTION_KEY`, `JWT_SECRET` (команди генерації — у файлі), `TG_DEFAULT_API_ID/HASH`,
`ANTHROPIC_API_KEY`, `ALERT_BOT_TOKEN` + `ALERT_CHAT_ID`. **Збережіть `SESSION_ENCRYPTION_KEY` окремо (менеджер паролів): без нього сесії акаунтів не відновити.**

## 6. Образи
Образи збирає CI, тож спершу потрібен хоч один успішний прогін на `main` (крок 1) — він запушить `tgaibot-api`, `tgaibot-web`, `tgaibot-backup` у GHCR. На сервері увійдіть у GHCR
(токен GitHub з правом `read:packages`: Settings → Developer settings → Personal access tokens):
```sh
echo <токен> | docker login ghcr.io -u <ваш-логін> --password-stdin
```

## 7. Перший запуск і HTTPS
```sh
cd /opt/tgaibot
./init-letsencrypt.sh you@example.com --staging     # пробний сертифікат (без ліміту)
./init-letsencrypt.sh you@example.com               # справжній
```
Відкрийте `https://panel.example.com`. Створіть власника:
```sh
docker compose -f docker-compose.prod.yml run --rm api python -m app.cli user create --email you@example.com --role owner
```

## 8. Автодеплой із GitHub
Repo → Settings → Secrets and variables → Actions:
| | значення |
|---|---|
| secret `VPS_HOST` | IP сервера |
| secret `VPS_USER` | `deploy` |
| secret `VPS_SSH_KEY` | вміст `~/.ssh/tgaibot_deploy` (приватний) |
| secret `VPS_KNOWN_HOSTS` | `ssh-keyscan -t ed25519 <IP>` |
| secret `VPS_DEPLOY_PATH` | `/opt/tgaibot` |
| variable `DOMAIN` | `panel.example.com` |

Далі кожен пуш у `main` з зеленими тестами сам деплоїть. Для ручного підтвердження: Settings → Environments → `production` → Required reviewers.

## 9. Перевірка після запуску
- `https://panel.example.com/health` → `{"status":"ok"}`; сертифікат чинний (замок), `http://` перекидає на `https://`.
- Вхід власником, `Адмін → Огляд`: воркер «працює», черга 0.
- Бекап: `docker compose -f docker-compose.prod.yml run --rm backup once` → файли в `backups`; у Telegram прийшло сповіщення від бота.
- `ssh` за паролем вимкнено, `ufw status` — лише 22/80/443.

## 10. Telegram Login (за бажанням)
@BotFather → ваш бот → `/setdomain` → `panel.example.com`. У `.env`: `TELEGRAM_LOGIN_BOT_TOKEN`, `TELEGRAM_LOGIN_BOT_USERNAME`; `docker compose -f docker-compose.prod.yml up -d api`.

## 11. Оплата CryptoBot (за бажанням)
@CryptoBot → Crypto Pay → Create App (спершу **testnet**: @CryptoTestnetBot) → Webhooks → URL `https://panel.example.com/api/v1/billing/webhook/cryptobot`. У `.env`: `CRYPTOBOT_TOKEN`, `CRYPTOBOT_TESTNET=true`.
Оплатіть тестовий рахунок, перевірте, що підписка активувалась і повторний вебхук нічого не змінює; потім mainnet-токен і `CRYPTOBOT_TESTNET=false`.
