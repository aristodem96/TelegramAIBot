# Модуль: SEO — публічні сторінки трьома мовами (ADR-051)

## Що публічне, а що ні
Публічні сторінки: `/`, `/terms`, `/privacy`, `/login`, `/register` — кожна українською, російською й англійською. Усе інше (`/accounts`, `/chats`, `/posts`, `/campaigns`, `/analytics`, `/billing`, `/settings`, `/admin`, `/faq` …) — застосунок за логіном, пошуку він не потрібен.
`/faq` — **сторінка застосунку** (маршрут під `RequireAuth`): без логіну Googlebot бачить лише перехід на `/login`, тому вона лишається в `Disallow` і не індексується. Публічні питання-відповіді — секція `#faq` на лендингу.

## Адреси (`frontend/src/lib/publicPaths.ts`)
| Сторінка | Українська (без префікса) | Російська | Англійська |
|---|---|---|---|
| Головна | `/` | `/ru/` | `/en/` |
| Умови | `/terms` | `/ru/terms` | `/en/terms` |
| Політика | `/privacy` | `/ru/privacy` | `/en/privacy` |
| Вхід | `/login` | `/ru/login` | `/en/login` |
| Реєстрація | `/register` | `/ru/register` | `/en/register` |

Мовні головні — **зі слешем** (`/ru/`); `/ru` → 301 на `/ru/`. Решта — без слеша; `/ru/terms/` → 301 на `/ru/terms`. `/index.html` → 301 на `/`, `/ru/index.html` → `/ru/`, `/en/index.html` → `/en/`.

## Мова публічної сторінки — тільки з адреси
Googlebot приходить переважно з американських IP й як англомовний відвідувач; будь-яка автоматична переадресація за мовою відправила б його на `/en/`, і українська з російською випали б з індексу.
- Мова публічної сторінки береться **лише з адреси** (`detectLanguage(pathname)`); не з `navigator.language`, `Accept-Language`, IP чи країни — ні в nginx, ні в клієнті.
- У застосунку за логіном мова працює як раніше: збережений вибір → мова браузера → українська. `LanguageSync` у `App.tsx` перемикає мову за адресою, коли користувач переходить між публічною частиною й застосунком.
- **Перемикач мов** на публічних сторінках — три звичайні `<a href>` на ту саму сторінку (`LanguageSwitch`), клік запам'ятовує вибір, підвантажує мову й лише тоді переходить. У застосунку — `<select>` як і було.
- **Плашка-підказка** (`LanguageBanner`): мова браузера (uk/ru/en) відрізняється від мови сторінки → знизу «Ця сторінка є українською / Эта страница есть на русском / This page is available in English» мовою браузера з посиланням на ту саму сторінку. Лише в клієнті, `position: fixed` (не зсуває вміст), у пререндереному HTML її немає. Закриття запам'ятовується (`language-hint-dismissed`).
- **Єдиний виняток:** відвідувач, який раніше **сам** обрав ru/en (посилання мов або налаштування), відкриває `/` і браузер відомо не залогінений (`session-hint` = `0`) → `theme-init.js` до першого малювання веде на `/ru/` чи `/en/`; для ще невідомого стану те саме робить `RequireAuth`, коли сесії не виявилось. Лише для головної; сторінки з префіксом ніколи не переносяться; бот збереженого вибору не має.
- `session-hint` (`1` — була сесія, `0` — не залогінений) — лише прапорець, не токен. Поки сесія відновлюється, залогінений на `/` бачить спінер, а не лендинг.

## Пререндер (`frontend/scripts/prerender.mjs`)
Власний скрипт на `react-dom/server` (не `vite-react-ssg`: довелося б переписувати роутер; не Puppeteer: важкий і крихкий у CI). `npm run build` = `tsc -b` → `vite build` (застосунок) → `vite build --config vite.ssr.config.ts` (бандл `src/entry-server.tsx`) → `node scripts/prerender.mjs`.
- 15 файлів `dist/_pages/<lang>/<page>.html` (5 сторінок × 3 мови) + `dist/404.html` + `dist/sitemap.xml`. Збудований `index.html` застосунку перейменовано в `dist/app.html` (плагін `appShell` у `vite.config.ts`): `/index.html` більше не сторінка.
- Кожен файл: `<html lang data-seo="page:lang">`, унікальні `title` і `description`, `canonical` на себе, `hreflang` uk/ru/en + `x-default` (на українську), `og:*` з `og:locale` і `og:locale:alternate`, `twitter:*`, JSON-LD (`WebApplication` для головної, `WebPage` для документів) з `inLanguage` і `url`; `login` і `register` — `noindex, follow`.
- Теги описані **однією** функцією (`src/lib/seo.ts`): пререндер пише їх у HTML, клієнт (`SeoSync`) застосовує ті самі при переході між сторінками без перезавантаження. На першому завантаженні `data-seo` на `<html>` збігається — теги не переписуються. Для застосунку `applyHead(appHead)` ставить `noindex` і прибирає теги сторінки.
- Адреса сайту в тегах — плейсхолдер `__SITE_URL__`; nginx підставляє справжній через `sub_filter` (збірка домену не знає). Канонікал, який раніше брався з `$page_path` (і для `/` виходив `/index.html`), прибрано.
- **Гідратація:** `main.tsx` робить `hydrateRoot`, якщо в `#root` є розмітка (виняток — `/` для браузера з `session-hint=1`: там HTML містить лендинг, а не панель, тому `createRoot`). Перший рендер публічних сторінок не залежить від сесії (`useAuth` має серверний знімок «анонім», `/` показує лендинг, поки сесія відновлюється).
- **Ціни:** під час збирання скрипт бере `PRERENDER_PLANS_URL` (CI: `https://$DOMAIN/api/v1/billing/plans`, build-arg у `web.Dockerfile`); якщо не задано чи API мовчить — знімок `frontend/scripts/plans.fallback.json` (збірка про це попереджає). Тарифи йдуть у розмітку і як `<script type="application/json" id="prerendered-plans">`; клієнт кладе їх у кеш React Query до гідратації (розмітка збігається, mismatch немає) і одразу перезапитує API: змінена ціна з'являється вже після гідратації. `/api/` у `robots.txt` лишається закритим.

## sitemap.xml
Генерується збіркою: лише 9 адрес (`/`, `/ru/`, `/en/`, `/terms`, `/ru/terms`, `/en/terms`, `/privacy`, `/ru/privacy`, `/en/privacy`), у кожній `xhtml:link` на три мови + `x-default`. `login` і `register` у sitemap немає.
**`lastmod` — справжня дата зміни вмісту**, а не дата збірки: `frontend/seo-content.json` тримає для `home` / `terms` / `privacy` хеш усіх текстів сторінки (усі три мови) і дату. Тест `src/lib/seoContent.test.ts` падає, коли текст змінено, а файл — ні; виправляє `node scripts/seo-content.mjs --update` (ставить сьогоднішню дату тим сторінкам, що змінилися) і коміт файлу. Тарифи в хеш не входять.

## robots.txt, service worker, nginx
- `robots.txt` (у шаблоні nginx): `Disallow` для `/api/`, `/r/` і сторінок застосунку, `Sitemap: https://DOMAIN/sitemap.xml`. `/login` і `/register` **не** закриті: `noindex` бот може прочитати, лише відкривши сторінку.
- **Service worker** (`vite.config.ts`): `skipWaiting`, `clientsClaim`, `cleanupOutdatedCaches`; `navigateFallback: '/app.html'` лише для адрес застосунку (`navigateFallbackAllowlist`), публічні сторінки SW не підміняє оболонкою (мережа → власний пререндер). Прекеш — `app.html` (не `index.html`): запит SW до `/index.html` не потрапляє на 301. Старий SW замінюється одразу, його кеш чиститься.
- **nginx** (`deploy/nginx/default.conf.template`, `security_headers.conf`, `public_page.conf`): TLS термінується в самому контейнері (80/443 назовні, проксі перед ним немає), `:80` → 301 на `https://DOMAIN$request_uri` (і для `www`); публічні сторінки — `try_files` на конкретні файли; оболонка `app.html` (`X-Robots-Tag: noindex`) лише для адрес застосунку; усе інше — справжня 404 зі сторінкою `404.html` (`noindex`); жодних мовних переадресацій; `/api/`, `/r/`, `/health` без змін.
