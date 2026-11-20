// Texts of the public legal pages (/terms, /privacy) in every interface language. They are documents, not interface
// strings, so they live here and not in the i18n JSON. Keep the three languages in step and bump UPDATED on a change.

export type LegalDoc = 'terms' | 'privacy'
export type LegalLang = 'uk' | 'en' | 'ru'

export interface LegalText {
  title: string
  sections: { h: string; p: string[] }[]
}

export const CONTACT_EMAIL = 'telebot.my@gmail.com'
export const UPDATED = '2026-11-20'

export const LEGAL: Record<LegalLang, Record<LegalDoc, LegalText>> = {
  uk: {
    terms: {
      title: 'Умови використання',
      sections: [
        {
          h: '1. Про сервіс',
          p: [
            'Telebot (telebot.my) — незалежний онлайн-сервіс для планування й публікації повідомлень у групах Telegram і в коментарях до постів каналів від імені акаунтів Telegram, якими керує сам користувач.',
            'Telebot не пов’язаний з Telegram FZ-LLC, не схвалений і не підтримується ним; «Telegram» — торгова марка її власника. Сервіс не є офіційним застосунком Telegram і не видає себе за нього.',
            'Користуючись сервісом, ви погоджуєтеся з цими умовами і з Політикою конфіденційності. Якщо не погоджуєтеся — не користуйтеся сервісом.',
          ],
        },
        {
          h: '2. Кабінет',
          p: [
            'Для роботи потрібен кабінет: реєстрація за email і паролем, через Google-акаунт або через офіційний віджет входу Telegram.',
            'Вам має бути щонайменше 18 років.',
            'Ви відповідаєте за збереження пароля і за дії у своєму кабінеті. Якщо підозрюєте чужий доступ — змініть пароль і напишіть нам.',
          ],
        },
        {
          h: '3. Акаунти Telegram',
          p: [
            'Підключати можна лише акаунти Telegram, які належать вам або якими ви маєте законне право керувати.',
            'Код входу, пароль двоетапної перевірки чи файл сесії вводяться тільки у вашому кабінеті на telebot.my. Ми ніколи не просимо їх у листах, повідомленнях чи на інших сайтах.',
            'Сервіс виконує від імені акаунта лише ті дії, які ви налаштували: публікації, вступ у групи, синхронізацію чатів тощо.',
            'Telegram має власні правила й ліміти і може обмежити або заблокувати акаунт. Сервіс дотримується лімітів, але не може гарантувати, що Telegram не застосує обмежень, і не відповідає за них.',
            'Ви можете будь-коли видалити акаунт з кабінету або завершити сесію сервісу в Telegram: Налаштування → Пристрої.',
          ],
        },
        {
          h: '4. Що заборонено',
          p: [
            'Надсилати спам: у чати, де реклама заборонена правилами, або людям, які на це не погоджувалися.',
            'Шахрайство, фішинг, збирання чужих паролів, кодів чи персональних даних.',
            'Незаконний контент, погрози, переслідування, мова ворожнечі, поширення шкідливих програм.',
            'Видавати себе за інших людей, компанії чи за сам Telegram.',
            'Порушувати Умови обслуговування Telegram і правила спільнот, у які ви пишете.',
            'Обходити ліміти тарифу, втручатися в роботу сервісу чи намагатися отримати доступ до чужих кабінетів.',
            'Ми перевіряємо публікації (зокрема за стоп-словами) і можемо без попередження зупинити кампанії, акаунти чи кабінет, що порушують ці правила.',
          ],
        },
        {
          h: '5. Тексти й AI',
          p: [
            'Ви відповідаєте за все, що публікується від імені ваших акаунтів, зокрема за тексти, створені AI.',
            'Тексти за вашим завданням генерує модель Claude компанії Anthropic. Перевіряйте їх перед публікацією: AI може помилятися.',
            'Права на ваші тексти й медіа лишаються за вами. Ви дозволяєте сервісу зберігати й надсилати їх лише для виконання ваших завдань.',
          ],
        },
        {
          h: '6. Тарифи й оплата',
          p: [
            'Тарифи, ціни й ліміти наведено на головній сторінці і в кабінеті. Новий кабінет отримує пробний період.',
            'Оплата — у криптовалюті через CryptoBot або банківською карткою (гривні, рублі) через платіжного партнера Payou на його сторінці. Підписка діє оплачений період; після нього є пільговий період, далі кампанії ставляться на паузу, а ваші дані зберігаються.',
            'Після активації підписки кошти не повертаються. Якщо оплата пройшла, а тариф не увімкнувся, напишіть на адресу з розділу «Контакти» — розберемося.',
          ],
        },
        {
          h: '7. Доступність і відповідальність',
          p: [
            'Сервіс надається «як є». Ми дбаємо про стабільну роботу, але можливі перерви на оновлення або з причин, що від нас не залежать (зокрема збої Telegram).',
            'Ми не гарантуємо конкретних результатів публікацій: охоплень, відповідей чи продажів.',
            'У межах, дозволених законом, наша відповідальність обмежена сумою, яку ви сплатили за останній оплачений період.',
          ],
        },
        {
          h: '8. Припинення',
          p: [
            'Ви можете припинити користування будь-коли і попросити видалити кабінет і дані (див. Політику конфіденційності).',
            'Ми можемо закрити доступ до кабінету в разі порушення цих умов.',
          ],
        },
        {
          h: '9. Зміни умов',
          p: [
            'Ми можемо оновлювати ці умови. Нова редакція публікується на цій сторінці з датою оновлення; подальше користування сервісом означає згоду з нею.',
          ],
        },
      ],
    },
    privacy: {
      title: 'Політика конфіденційності',
      sections: [
        {
          h: '1. Про цю політику',
          p: [
            'Ця політика пояснює, які дані збирає сервіс Telebot (telebot.my), навіщо, кому їх передає і як ви можете ними керувати.',
          ],
        },
        {
          h: '2. Які дані ми збираємо',
          p: [
            'Кабінет: email, пароль у вигляді незворотного хешу (сам пароль ми не зберігаємо), дата прийняття умов. Якщо ви входите через Telegram — ваш Telegram ID, ім’я, username і фото, які передає офіційний віджет входу Telegram. Якщо ви входите через Google — email, ім’я та ідентифікатор Google-акаунта, які передає Google; пароль від Google ми не бачимо.',
            'Підключені акаунти Telegram: номер телефону, ім’я, username, статус Premium, країна, список чатів і папок, а також сесія Telegram, яка зберігається тільки в зашифрованому вигляді.',
            'Ваш контент: пости, медіафайли, шаблони, кампанії, історія й результати публікацій, переписка з AI-помічником.',
            'Автовідповіді: коли людина пише вашому акаунту в особисті, а в кампанії ввімкнено автовідповідач, ми зберігаємо її ім’я, username, Telegram id, текст її останніх повідомлень і нашу відповідь — щоб відповісти один раз і показати вам це у «Вхідних».',
            'Технічні дані: IP-адреса й браузер під час входу і змін у кабінеті (журнал безпеки), cookie входу.',
            'Оплата: номер, сума й статус рахунку CryptoBot або заявки Payou. Даних гаманців чи банківських карт ми не отримуємо — картку ви вводите на сторінці Payou.',
          ],
        },
        {
          h: '3. Навіщо',
          p: [
            'Щоб надавати сервіс: виконувати ваші публікації та інші завдання, показувати статистику.',
            'Для безпеки: захист кабінетів, розслідування зловживань, модерація.',
            'Для оплати підписки й підтримки користувачів.',
            'Ми не продаємо дані, не показуємо рекламу і не використовуємо дані для рекламних профілів.',
          ],
        },
        {
          h: '4. Кому передаються дані',
          p: [
            'Telegram — дії, які ви доручили виконати від імені своїх акаунтів.',
            'Anthropic (модель Claude) — текст вашого завдання для AI, а в AI-чаті кампаній також імена й username ваших акаунтів, назви чатів і постів; для AI-автовідповідей — ім’я людини й текст її повідомлень; для гортання за персоною — інтереси персони й назви чатів акаунта. Номери телефонів і сесії не передаються.',
            'CryptoBot — сума й опис рахунку для оплати підписки.',
            'Payou — сума, номер заявки, ідентифікатор вашого кабінету й знеособлена адреса (не ваша пошта) для оплати карткою.',
            'Хостинг-провайдер — зберігає сервер, на якому працює сервіс.',
            'Державним органам — лише якщо цього вимагає закон.',
          ],
        },
        {
          h: '5. Cookie і локальне сховище',
          p: [
            'Ми використовуємо лише необхідну cookie входу (недоступна для скриптів сторінки, діє до 30 днів) і зберігаємо у вашому браузері обрані мову й тему. Якщо ви прийшли за рекламним посиланням проєкту, ми ставимо cookie з кодом цього посилання (до 30 днів), щоб знати, яка реклама працює; особистих даних вона не містить. Для підрахунку переходів ми зберігаємо тип пристрою, браузер, мову й сайт, звідки ви прийшли; саму IP-адресу не зберігаємо, лише її односторонній хеш для підрахунку унікальних відвідувачів. Ваш браузер також до 30 днів пам’ятає, звідки ви прийшли на сайт (рекламні мітки посилання, сайт-джерело, перша сторінка); ці дані надсилаються нам лише разом із реєстрацією, щоб знати, яка реклама працює.',
            'Рекламних і аналітичних трекерів немає. На сторінках входу й реєстрації завантажується офіційний віджет входу з telegram.org.',
          ],
        },
        {
          h: '6. Зберігання й захист',
          p: [
            'Зв’язок із сайтом шифрується (HTTPS), сесії Telegram зберігаються зашифрованими, доступ до сервера мають лише адміністратори сервісу.',
            'Дані кабінету зберігаються, поки існує кабінет. Переписка з AI-помічником — 30 днів, резервні копії — 14 днів.',
          ],
        },
        {
          h: '7. Ваші права',
          p: [
            'Ви можете переглянути й змінити свої дані в кабінеті, видалити пости, кампанії й акаунти Telegram.',
            'Щоб отримати копію даних або повністю видалити кабінет, напишіть нам з email кабінету. Дані видаляються протягом 30 днів, з резервних копій — коли ті застаріють.',
            'Сесію сервісу в акаунті Telegram можна будь-коли завершити в Telegram: Налаштування → Пристрої.',
          ],
        },
        {
          h: '8. Діти',
          p: ['Сервіс призначений для осіб від 18 років. Ми свідомо не збираємо дані дітей.'],
        },
        {
          h: '9. Зміни політики',
          p: ['Нова редакція публікується на цій сторінці з датою оновлення.'],
        },
      ],
    },
  },

  en: {
    terms: {
      title: 'Terms of Service',
      sections: [
        {
          h: '1. About the service',
          p: [
            'Telebot (telebot.my) is an independent online service for scheduling and publishing messages in Telegram groups and in comments under channel posts on behalf of Telegram accounts that the user controls.',
            'Telebot is not affiliated with, endorsed or supported by Telegram FZ-LLC; “Telegram” is a trademark of its owner. The service is not an official Telegram app and does not pretend to be one.',
            'By using the service you agree to these terms and to the Privacy Policy. If you do not agree, do not use the service.',
          ],
        },
        {
          h: '2. Your workspace',
          p: [
            'You need a workspace: sign up with an e-mail and password, with a Google account or with the official Telegram Login Widget.',
            'You must be at least 18 years old.',
            'You are responsible for keeping your password safe and for the actions in your workspace. If you suspect someone else has access, change the password and contact us.',
          ],
        },
        {
          h: '3. Telegram accounts',
          p: [
            'You may connect only Telegram accounts that belong to you or that you are legally entitled to manage.',
            'Login codes, two-step verification passwords and session files are entered only in your workspace on telebot.my. We never ask for them by e-mail, in messages or on other websites.',
            'The service performs on behalf of an account only the actions you set up: posting, joining groups, syncing chats and the like.',
            'Telegram has its own rules and limits and may restrict or ban an account. The service keeps to the limits but cannot guarantee that Telegram will not apply restrictions and is not liable for them.',
            'You can remove an account from your workspace at any time or end the service’s session in Telegram: Settings → Devices.',
          ],
        },
        {
          h: '4. What is not allowed',
          p: [
            'Spam: posting where the chat rules forbid advertising or messaging people who have not agreed to it.',
            'Fraud, phishing, collecting other people’s passwords, codes or personal data.',
            'Illegal content, threats, harassment, hate speech, spreading malware.',
            'Impersonating other people, companies or Telegram itself.',
            'Breaking Telegram’s Terms of Service or the rules of the communities you post to.',
            'Getting around plan limits, interfering with the service or trying to access other users’ workspaces.',
            'We check publications (including by stop words) and may stop campaigns, accounts or a workspace that break these rules without notice.',
          ],
        },
        {
          h: '5. Texts and AI',
          p: [
            'You are responsible for everything published on behalf of your accounts, including texts written by AI.',
            'Texts for your tasks are generated by the Claude model of Anthropic. Review them before publishing: AI can make mistakes.',
            'Your texts and media remain yours. You allow the service to store and send them only to carry out your tasks.',
          ],
        },
        {
          h: '6. Plans and payment',
          p: [
            'Plans, prices and limits are shown on the home page and in the workspace. A new workspace gets a trial period.',
            'Payment is in cryptocurrency through CryptoBot or by bank card (UAH, RUB) through the payment partner Payou on its page. A subscription lasts the paid period; after it there is a grace period, then campaigns are paused and your data is kept.',
            'Payments are not refunded once the subscription is activated. If you paid but the plan did not switch on, write to the address in the “Contact” section and we will sort it out.',
          ],
        },
        {
          h: '7. Availability and liability',
          p: [
            'The service is provided “as is”. We work to keep it stable, but there may be interruptions for updates or for reasons beyond our control (including Telegram outages).',
            'We do not guarantee specific results of publications such as reach, replies or sales.',
            'To the extent permitted by law, our liability is limited to the amount you paid for the last paid period.',
          ],
        },
        {
          h: '8. Termination',
          p: [
            'You may stop using the service at any time and ask us to delete your workspace and data (see the Privacy Policy).',
            'We may close access to a workspace that breaks these terms.',
          ],
        },
        {
          h: '9. Changes',
          p: [
            'We may update these terms. A new version is published on this page with the date of update; continuing to use the service means you accept it.',
          ],
        },
      ],
    },
    privacy: {
      title: 'Privacy Policy',
      sections: [
        {
          h: '1. About this policy',
          p: [
            'This policy explains what data the Telebot service (telebot.my) collects, why, who it is shared with and how you can control it.',
          ],
        },
        {
          h: '2. Data we collect',
          p: [
            'Workspace: e-mail, the password as an irreversible hash (we do not store the password itself), the date you accepted the terms. If you sign in with Telegram — your Telegram ID, name, username and photo passed by the official Telegram Login Widget. If you sign in with Google — the e-mail, name and Google account ID that Google passes; we never see your Google password.',
            'Connected Telegram accounts: phone number, name, username, Premium status, country, the list of chats and folders, and the Telegram session, which is stored only encrypted.',
            'Your content: posts, media files, templates, campaigns, the history and results of publications, conversations with the AI assistant.',
            'Auto-replies: when someone messages your account privately and the campaign has an auto-reply, we keep their name, username, Telegram id, the text of their latest messages and our reply — to answer them once and show it to you in “Incoming”.',
            'Technical data: IP address and browser when you sign in and change things in the workspace (security log), the sign-in cookie.',
            'Payments: number, amount and status of the CryptoBot invoice or the Payou order. We do not receive wallet or bank card details — you enter the card on the Payou page.',
          ],
        },
        {
          h: '3. Why',
          p: [
            'To provide the service: carry out your publications and other tasks, show statistics.',
            'For security: protecting workspaces, investigating abuse, moderation.',
            'For subscription payments and user support.',
            'We do not sell data, show ads or use data for advertising profiles.',
          ],
        },
        {
          h: '4. Who data is shared with',
          p: [
            'Telegram — the actions you asked to perform on behalf of your accounts.',
            'Anthropic (the Claude model) — the text of your AI task, and in the campaign AI chat also the names and usernames of your accounts and the titles of chats and posts; for AI auto-replies, the person’s first name and the text of their messages; for browsing by persona, the persona’s interests and the titles of the account’s chats. Phone numbers and sessions are not shared.',
            'CryptoBot — the amount and description of the invoice for a subscription payment.',
            'Payou — the amount, the order number, your workspace ID and an impersonal address (not your e-mail) for card payments.',
            'Hosting provider — keeps the server the service runs on.',
            'Public authorities — only when required by law.',
          ],
        },
        {
          h: '5. Cookies and local storage',
          p: [
            'We use only the necessary sign-in cookie (not readable by page scripts, valid for up to 30 days) and keep your chosen language and theme in your browser. If you arrive through an advertising link of the project, we set a cookie with the code of that link (up to 30 days) to know which advertising works; it holds no personal data. To count visits we store the device type, browser, language and the site you came from; we do not store the IP address itself, only a one-way hash of it to count unique visitors. Your browser also remembers for up to 30 days where you came to the site from (the advertising marks of the link, the referring site, the first page); this is sent to us only together with your registration, to know which advertising works.',
            'There are no advertising or analytics trackers. The sign-in and sign-up pages load the official login widget from telegram.org.',
          ],
        },
        {
          h: '6. Storage and protection',
          p: [
            'The connection to the site is encrypted (HTTPS), Telegram sessions are stored encrypted, and only the service administrators have access to the server.',
            'Workspace data is kept while the workspace exists. Conversations with the AI assistant are kept for 30 days, backups for 14 days.',
          ],
        },
        {
          h: '7. Your rights',
          p: [
            'You can view and change your data in the workspace and delete posts, campaigns and Telegram accounts.',
            'To get a copy of your data or delete the workspace completely, write to us from the workspace e-mail. Data is deleted within 30 days, and from backups as they expire.',
            'You can end the service’s session in a Telegram account at any time in Telegram: Settings → Devices.',
          ],
        },
        {
          h: '8. Children',
          p: ['The service is for people aged 18 and over. We do not knowingly collect data of children.'],
        },
        {
          h: '9. Changes',
          p: ['A new version is published on this page with the date of update.'],
        },
      ],
    },
  },

  ru: {
    terms: {
      title: 'Условия использования',
      sections: [
        {
          h: '1. О сервисе',
          p: [
            'Telebot (telebot.my) — независимый онлайн-сервис для планирования и публикации сообщений в группах Telegram и в комментариях к постам каналов от имени аккаунтов Telegram, которыми управляет сам пользователь.',
            'Telebot не связан с Telegram FZ-LLC, не одобрен и не поддерживается им; «Telegram» — товарный знак его владельца. Сервис не является официальным приложением Telegram и не выдаёт себя за него.',
            'Пользуясь сервисом, вы соглашаетесь с этими условиями и с Политикой конфиденциальности. Если не согласны — не пользуйтесь сервисом.',
          ],
        },
        {
          h: '2. Кабинет',
          p: [
            'Для работы нужен кабинет: регистрация по email и паролю, через Google-аккаунт или через официальный виджет входа Telegram.',
            'Вам должно быть не меньше 18 лет.',
            'Вы отвечаете за сохранность пароля и за действия в своём кабинете. Если подозреваете чужой доступ — смените пароль и напишите нам.',
          ],
        },
        {
          h: '3. Аккаунты Telegram',
          p: [
            'Подключать можно только аккаунты Telegram, которые принадлежат вам или которыми вы вправе управлять по закону.',
            'Код входа, пароль двухэтапной проверки или файл сессии вводятся только в вашем кабинете на telebot.my. Мы никогда не просим их в письмах, сообщениях или на других сайтах.',
            'Сервис выполняет от имени аккаунта только те действия, которые вы настроили: публикации, вступление в группы, синхронизацию чатов и т. п.',
            'У Telegram свои правила и лимиты, он может ограничить или заблокировать аккаунт. Сервис соблюдает лимиты, но не может гарантировать, что Telegram не применит ограничений, и не отвечает за них.',
            'Вы можете в любой момент удалить аккаунт из кабинета или завершить сессию сервиса в Telegram: Настройки → Устройства.',
          ],
        },
        {
          h: '4. Что запрещено',
          p: [
            'Рассылать спам: в чаты, где реклама запрещена правилами, или людям, которые на это не соглашались.',
            'Мошенничество, фишинг, сбор чужих паролей, кодов или персональных данных.',
            'Незаконный контент, угрозы, преследование, язык вражды, распространение вредоносных программ.',
            'Выдавать себя за других людей, компании или за сам Telegram.',
            'Нарушать Условия обслуживания Telegram и правила сообществ, в которые вы пишете.',
            'Обходить лимиты тарифа, вмешиваться в работу сервиса или пытаться получить доступ к чужим кабинетам.',
            'Мы проверяем публикации (в том числе по стоп-словам) и можем без предупреждения остановить кампании, аккаунты или кабинет, нарушающие эти правила.',
          ],
        },
        {
          h: '5. Тексты и AI',
          p: [
            'Вы отвечаете за всё, что публикуется от имени ваших аккаунтов, в том числе за тексты, созданные AI.',
            'Тексты по вашему заданию генерирует модель Claude компании Anthropic. Проверяйте их перед публикацией: AI может ошибаться.',
            'Права на ваши тексты и медиа остаются за вами. Вы разрешаете сервису хранить и отправлять их только для выполнения ваших заданий.',
          ],
        },
        {
          h: '6. Тарифы и оплата',
          p: [
            'Тарифы, цены и лимиты указаны на главной странице и в кабинете. Новый кабинет получает пробный период.',
            'Оплата — в криптовалюте через CryptoBot или банковской картой (гривны, рубли) через платёжного партнёра Payou на его странице. Подписка действует оплаченный период; после него есть льготный период, затем кампании ставятся на паузу, а ваши данные сохраняются.',
            'После активации подписки средства не возвращаются. Если оплата прошла, а тариф не включился, напишите на адрес из раздела «Контакты» — разберёмся.',
          ],
        },
        {
          h: '7. Доступность и ответственность',
          p: [
            'Сервис предоставляется «как есть». Мы заботимся о стабильной работе, но возможны перерывы на обновления или по не зависящим от нас причинам (в том числе сбои Telegram).',
            'Мы не гарантируем конкретных результатов публикаций: охватов, ответов или продаж.',
            'В пределах, допустимых законом, наша ответственность ограничена суммой, которую вы заплатили за последний оплаченный период.',
          ],
        },
        {
          h: '8. Прекращение',
          p: [
            'Вы можете прекратить пользоваться сервисом в любой момент и попросить удалить кабинет и данные (см. Политику конфиденциальности).',
            'Мы можем закрыть доступ к кабинету при нарушении этих условий.',
          ],
        },
        {
          h: '9. Изменения условий',
          p: [
            'Мы можем обновлять эти условия. Новая редакция публикуется на этой странице с датой обновления; дальнейшее использование сервиса означает согласие с ней.',
          ],
        },
      ],
    },
    privacy: {
      title: 'Политика конфиденциальности',
      sections: [
        {
          h: '1. Об этой политике',
          p: [
            'Эта политика объясняет, какие данные собирает сервис Telebot (telebot.my), зачем, кому их передаёт и как вы можете ими управлять.',
          ],
        },
        {
          h: '2. Какие данные мы собираем',
          p: [
            'Кабинет: email, пароль в виде необратимого хеша (сам пароль мы не храним), дата принятия условий. Если вы входите через Telegram — ваш Telegram ID, имя, username и фото, которые передаёт официальный виджет входа Telegram. Если вы входите через Google — email, имя и идентификатор Google-аккаунта, которые передаёт Google; пароль от Google мы не видим.',
            'Подключённые аккаунты Telegram: номер телефона, имя, username, статус Premium, страна, список чатов и папок, а также сессия Telegram, которая хранится только в зашифрованном виде.',
            'Ваш контент: посты, медиафайлы, шаблоны, кампании, история и результаты публикаций, переписка с AI-помощником.',
            'Автоответы: когда человек пишет вашему аккаунту в личные, а в кампании включён автоответчик, мы храним его имя, username, Telegram id, текст его последних сообщений и наш ответ — чтобы ответить один раз и показать вам это во «Входящих».',
            'Технические данные: IP-адрес и браузер при входе и изменениях в кабинете (журнал безопасности), cookie входа.',
            'Оплата: номер, сумма и статус счёта CryptoBot или заявки Payou. Данных кошельков или банковских карт мы не получаем — карту вы вводите на странице Payou.',
          ],
        },
        {
          h: '3. Зачем',
          p: [
            'Чтобы предоставлять сервис: выполнять ваши публикации и другие задания, показывать статистику.',
            'Для безопасности: защита кабинетов, расследование злоупотреблений, модерация.',
            'Для оплаты подписки и поддержки пользователей.',
            'Мы не продаём данные, не показываем рекламу и не используем данные для рекламных профилей.',
          ],
        },
        {
          h: '4. Кому передаются данные',
          p: [
            'Telegram — действия, которые вы поручили выполнить от имени своих аккаунтов.',
            'Anthropic (модель Claude) — текст вашего задания для AI, а в AI-чате кампаний также имена и username ваших аккаунтов, названия чатов и постов; для AI-автоответов — имя человека и текст его сообщений; для листания по персоне — интересы персоны и названия чатов аккаунта. Номера телефонов и сессии не передаются.',
            'CryptoBot — сумма и описание счёта для оплаты подписки.',
            'Payou — сумма, номер заявки, идентификатор вашего кабинета и обезличенный адрес (не ваша почта) для оплаты картой.',
            'Хостинг-провайдер — хранит сервер, на котором работает сервис.',
            'Государственным органам — только если этого требует закон.',
          ],
        },
        {
          h: '5. Cookie и локальное хранилище',
          p: [
            'Мы используем только необходимую cookie входа (недоступна скриптам страницы, действует до 30 дней) и храним в вашем браузере выбранные язык и тему. Если вы пришли по рекламной ссылке проекта, мы ставим cookie с кодом этой ссылки (до 30 дней), чтобы знать, какая реклама работает; личных данных она не содержит. Для подсчёта переходов мы храним тип устройства, браузер, язык и сайт, откуда вы пришли; сам IP-адрес не храним, только его односторонний хеш для подсчёта уникальных посетителей. Ваш браузер также до 30 дней помнит, откуда вы пришли на сайт (рекламные метки ссылки, сайт-источник, первая страница); эти данные отправляются нам только вместе с регистрацией, чтобы знать, какая реклама работает.',
            'Рекламных и аналитических трекеров нет. На страницах входа и регистрации загружается официальный виджет входа с telegram.org.',
          ],
        },
        {
          h: '6. Хранение и защита',
          p: [
            'Соединение с сайтом шифруется (HTTPS), сессии Telegram хранятся зашифрованными, доступ к серверу есть только у администраторов сервиса.',
            'Данные кабинета хранятся, пока существует кабинет. Переписка с AI-помощником — 30 дней, резервные копии — 14 дней.',
          ],
        },
        {
          h: '7. Ваши права',
          p: [
            'Вы можете просматривать и менять свои данные в кабинете, удалять посты, кампании и аккаунты Telegram.',
            'Чтобы получить копию данных или полностью удалить кабинет, напишите нам с email кабинета. Данные удаляются в течение 30 дней, из резервных копий — по мере их устаревания.',
            'Сессию сервиса в аккаунте Telegram можно в любой момент завершить в Telegram: Настройки → Устройства.',
          ],
        },
        {
          h: '8. Дети',
          p: ['Сервис предназначен для лиц от 18 лет. Мы сознательно не собираем данные детей.'],
        },
        {
          h: '9. Изменения политики',
          p: ['Новая редакция публикуется на этой странице с датой обновления.'],
        },
      ],
    },
  },
}
