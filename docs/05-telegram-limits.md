# 05 — Ліміти Telegram і обробка помилок

> Значення з позначкою «уточнити» перевірити на живому акаунті перед фіксацією в `core/tg_limits.py`.

## Ліміти повідомлень
| Параметр | Звичайний | Premium |
|---|---|---|
| Довжина тексту | 4096 | 4096 |
| Довжина підпису до медіа | 1024 | 2048 (уточнити) |
| Кастомні емодзі | ❌ | ✅ |
| Розмір файлу | 2 ГБ | 4 ГБ |
| Альбом | 2–10 елементів | 2–10 елементів |

- Довжина рахується в UTF-16 code units (так само offsets entities).
- Ліміт кількості entities в одному повідомленні — уточнити.

## Pre-flight перевірки групи (перед відправкою)
- Акаунт досі в групі, не забанений.
- Права групи (`default_banned_rights`) і акаунта: send_messages, send_media, send_photos/videos/docs, embed_links, send_polls.
- Slow mode: `slowmode_seconds` + час останнього нашого повідомлення.
- Група не стала каналом / не мігрувала (`migrated_to`).

## Обробка помилок Telethon
| Помилка | Дія |
|---|---|
| `FloodWaitError(seconds)` | Пауза акаунта на `seconds` + запас, задачу перепланувати |
| `SlowModeWaitError(seconds)` | Перепланувати публікацію в цю групу |
| `ChatWriteForbiddenError`, `UserBannedInChannelError`, `ChatSendMediaForbiddenError` | Позначити групу як недоступну для акаунта, сповістити |
| `PeerFloodError` | Зупинити акаунт, сповістити користувача |
| `MessageTooLongError`, `MediaCaptionTooLongError`, `EntitiesTooLongError` | Помилка валідації (не мала статись) → лог + fail |
| `AuthKeyUnregisteredError`, `SessionRevokedError`, `UserDeactivatedError` | Акаунт → статус `dead`, сповістити |
| `ChannelPrivateError`, `ChatIdInvalidError` | Група недоступна → прибрати з активних |
| `PeerFloodError`, `UserRestrictedError` | Пауза акаунта + перевірка в @SpamBot (ADR-019) |
| `FloodWaitError` ≥ 60 с | Пауза акаунта + одразу повідомлення @SpamBot (може зняти «мут»); `free` → повтор через 5 хв (ADR-019) |
| `BadRequestError` без конкретного класу (400, невідоме повідомлення) | Часто означає спамблок. Публікація/вступ: 3 поспіль → пауза 30 хв + перевірка @SpamBot; активність: 2 за сесію → вимкнути активність на 24 год + перевірка (ADR-019) |

## Вступ у групи та папки (уточнити)
| Параметр | Звичайний | Premium |
|---|---|---|
| Чатів (груп і каналів) на акаунт | 500 | 1000 |
| Папок, доданих за посиланням `addlist` | 2 | 20 |
| Чатів в одній папці | 100 | 200 |
| Інтервал між вступами одного акаунта (наш) | `TG_JOIN_INTERVAL`, дефолт 120 с | те саме |

- Часті вступи → `FloodWaitError`: пауза акаунта, решта вступів після паузи.
- Пошук за username (`ResolveUsername`) має окремий жорсткий ліміт на день — краще запрошення/папки.
- Деталі й коди помилок — `modules/joining.md`.

## Активність у паузах (уточнити)
| Параметр | Значення (наше) |
|---|---|
| Інтервал між запитами активності | `ACTIVITY_STEP_DELAY_MIN/MAX`, 1–2,5 с |
| Повідомлень за один `GetHistory` | `ACTIVITY_HISTORY_MIN/MAX`, 5–20 |
| Реакцій на акаунт | `ACTIVITY_MAX_REACTIONS_PER_HOUR` 20, `…_PER_DAY` 100 |
| Реакції лише на повідомлення не старші за | `ACTIVITY_REACTION_MAX_AGE_DAYS`, 3 дні |
| Кеш дозволених реакцій чату | `ACTIVITY_REACTIONS_TTL_HOURS`, 24 год |

- Відсутнє `available_reactions` у `ChatFull` трактуємо як «усі емодзі» — перевірити вживу.
- Деталі — `modules/idle-activity.md`.

## Rate limiting
- Мінімальний інтервал між повідомленнями одного акаунта — налаштування (дефолт визначимо).
- Одночасно тільки одне зʼєднання на сесію.
