# Telebot

**Екосистема для управління Telegram-акаунтами.** Один кабінет, у якому ваші акаунти (Telethon) працюють як єдина система:
підключення й контроль акаунтів (в тому числі **запасна сесія**, що підхоплює акаунт, коли основна вилетіла), **купівля Telegram Premium для акаунтів
карткою прямо з панелі** (картка з браузера йде платіжному провайдеру, до сервера не потрапляє), **розумний пошук груп за темою з AI** (точний і широкий
режими, оцінка «живості» груп) та формування з них папок, вступ і вихід з груп і папок, пости з валідацією й Premium-контентом, AI-генерація, кампанії
й автопостинг у групи та коментарі каналів (в тому числі з AI-чату), **особисті повідомлення людям зі списку**, автовідповідач, «живі» акаунти, каталог
груп від адміністрації, аналітика й активні задачі на головній.
Прод: https://telegram-ai-bot.my

**Статус:** див. [роадмап](docs/03-roadmap.md). Запуск веб-панелі — у [web-panel.md](docs/modules/web-panel.md).

## Документація
- [Огляд продукту](docs/00-overview.md)
- [Архітектура](docs/01-architecture.md)
- [Архітектурні рішення (ADR)](docs/02-decisions.md)
- [Роадмап](docs/03-roadmap.md)
- [Запуск у світ: GitHub, сервер, домен, HTTPS](deploy/GO-LIVE.md) · [деплой і бекапи](deploy/README.md)
- [Безпека](docs/04-security.md)
- [Ліміти Telegram](docs/05-telegram-limits.md)
- Модулі: [акаунти](docs/modules/accounts.md) · [постинг і валідація](docs/modules/posting.md) ·
  [AI](docs/modules/ai.md) · [аналітика](docs/modules/analytics.md) · [білінг](docs/modules/billing.md) ·
  [веб-панель](docs/modules/web-panel.md) · [адмінка](docs/modules/admin.md) ·
  [автовідповідач](docs/modules/auto-reply.md) ·
  [пошук груп і папки](docs/modules/discovery.md) ·
  [купівля Premium](docs/modules/accounts.md#купівля-telegram-premium-карткою-adr-045)
