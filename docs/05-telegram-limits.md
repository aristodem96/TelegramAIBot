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

## Rate limiting
- Мінімальний інтервал між повідомленнями одного акаунта — налаштування (дефолт визначимо).
- Одночасно тільки одне зʼєднання на сесію.
