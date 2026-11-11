from datetime import UTC, datetime, timedelta
from typing import Any

from telethon import errors as tg_errors
from telethon.tl import types as tl

from app.models import TgAccount
from app.models.enums import AccountEventType, AccountStatus, SpamStatus
from app.services.telegram import spam
from app.services.telegram.errors import is_unexplained_bad_request
from app.services.telegram.spam import SpamCheck, apply_spam_check, ask_spambot, parse_spambot_reply

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)

FREE_EN = "Good news, no limits are currently applied to your account. You’re free as a bird!"
LIMITED_EN = (
    "I’m afraid some Telegram users found your messages annoying and forwarded them to our team of moderators "
    "for inspection. ... Your account is now limited until 25 Nov 2026, 14:35 UTC."
)
LIMITED_FOREVER = (
    "Unfortunately, some actions can trigger a harsh response from our anti-spam systems. Your account is limited."  # noqa: E501
)
FREE_RU = "Ваш аккаунт свободен от каких-либо ограничений."
LIMITED_RU = "К сожалению, ваш аккаунт ограничен. Ограничения будут автоматически сняты 25 Nov 2026, 14:35 UTC."


class FakeDB:
    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, obj: Any) -> None:
        self.added.append(obj)


def bad_request():
    return tg_errors.BadRequestError(None, "SOMETHING_UNKNOWN")


def test_unexplained_bad_request() -> None:
    assert is_unexplained_bad_request(bad_request())
    assert not is_unexplained_bad_request(tg_errors.ChannelPrivateError(None))  # a known 400
    assert not is_unexplained_bad_request(tg_errors.PeerFloodError(None))


def test_parse_spambot_reply() -> None:
    assert parse_spambot_reply(FREE_EN).status == SpamStatus.FREE
    assert parse_spambot_reply(FREE_RU).status == SpamStatus.FREE  # "ограничений" inside a free answer
    limited = parse_spambot_reply(LIMITED_EN)
    assert limited.status == SpamStatus.LIMITED and limited.until == datetime(2026, 11, 25, 14, 35, tzinfo=UTC)
    assert parse_spambot_reply(LIMITED_RU).until == datetime(2026, 11, 25, 14, 35, tzinfo=UTC)
    forever = parse_spambot_reply(LIMITED_FOREVER)
    assert forever.status == SpamStatus.LIMITED and forever.until is None
    assert parse_spambot_reply("Hello! Choose an option").status == SpamStatus.UNKNOWN


def test_parse_spambot_reply_other_languages() -> None:
    # Real answer of a test account with lang_code "es" (2026-11-06).
    free_es = "Buenas noticias, no existen limitaciones aplicadas a tu cuenta actualmente. ¡Eres libre como un pájaro!"
    assert parse_spambot_reply(free_es).status == SpamStatus.FREE
    limited_es = "Lamentablemente, tu cuenta está limitada hasta el 3 de dic. de 2026, 09:05 UTC."
    check = parse_spambot_reply(limited_es)
    assert check.status == SpamStatus.LIMITED and check.until == datetime(2026, 12, 3, 9, 5, tzinfo=UTC)
    ru = "Ограничения будут сняты 7 января 2027 г., 18:00 UTC."
    assert parse_spambot_reply(ru).until == datetime(2027, 1, 7, 18, 0, tzinfo=UTC)
    uk = "Обмеження буде знято 12 листопада 2026, 08:30 UTC."
    assert parse_spambot_reply(uk).until == datetime(2026, 11, 12, 8, 30, tzinfo=UTC)
    # Unknown language, but a date with UTC is only given for a limit.
    other = parse_spambot_reply("Xyz qwerty 14 Mar 2027, 10:00 UTC")
    assert other.status == SpamStatus.LIMITED and other.until == datetime(2027, 3, 14, 10, 0, tzinfo=UTC)


class FakeClient:
    def __init__(self, replies_after: int | None, text: str = FREE_EN) -> None:
        self.replies_after = replies_after
        self.text = text
        self.polls = 0
        self.sent: list[str] = []

    async def get_input_entity(self, name):
        assert name == "SpamBot"
        return tl.InputPeerUser(178220800, 1)

    async def send_message(self, peer, text):
        self.sent.append(text)
        return tl.Message(id=10, peer_id=tl.PeerUser(178220800), date=NOW, message=text, out=True)

    async def get_messages(self, peer, limit, min_id):
        self.polls += 1
        if self.replies_after is None or self.polls < self.replies_after:
            return []
        return [tl.Message(id=11, peer_id=tl.PeerUser(178220800), date=NOW, message=self.text)]


async def no_sleep(seconds):
    pass


async def test_ask_spambot() -> None:
    client = FakeClient(replies_after=3, text=LIMITED_EN)
    check = await ask_spambot(client, sleep=no_sleep)
    assert client.sent == ["/start"] and client.polls == 3 and check.status == SpamStatus.LIMITED
    silent = FakeClient(replies_after=None)
    check = await ask_spambot(silent, sleep=no_sleep, attempts=4)
    assert check.status == SpamStatus.UNKNOWN and silent.polls == 4


def test_streak_threshold_and_reset(monkeypatch) -> None:
    monkeypatch.setattr(spam.get_settings(), "spam_suspect_threshold", 3)
    account = TgAccount(id=1, status=AccountStatus.ACTIVE)
    assert not spam.note_error(account, bad_request())
    assert not spam.note_error(account, tg_errors.ChannelPrivateError(None))  # known errors do not count or reset
    assert not spam.note_error(account, bad_request())
    spam.note_success(account)
    assert account.bad_request_streak == 0
    assert [spam.note_error(account, bad_request()) for _ in range(3)] == [False, False, True]


def held_account() -> tuple[FakeDB, TgAccount]:
    db, account = FakeDB(), TgAccount(id=1, status=AccountStatus.ACTIVE, bad_request_streak=3)
    spam.hold_for_check(db, account, "publish", bad_request(), NOW)  # type: ignore[arg-type]
    return db, account


def test_hold_then_limited_with_date() -> None:
    db, account = held_account()
    assert account.status == AccountStatus.PAUSED and account.paused_until == NOW + timedelta(minutes=30)
    assert account.last_error == spam.SUSPECTED and db.added[-1].data["code"] == spam.SUSPECTED
    until = NOW + timedelta(days=19)
    apply_spam_check(db, account, SpamCheck(SpamStatus.LIMITED, until, LIMITED_EN), "publish", NOW)  # type: ignore[arg-type]
    assert account.paused_until == until and account.last_error == spam.BLOCKED
    assert account.spam_status == SpamStatus.LIMITED and account.spam_until == until and account.spam_checked_at == NOW
    event = db.added[-1]
    assert event.type == AccountEventType.SPAM_CHECK and event.data["status"] == "limited"


def test_limited_without_date_and_unknown() -> None:
    db, account = held_account()
    apply_spam_check(db, account, SpamCheck(SpamStatus.LIMITED, None, LIMITED_FOREVER), "publish", NOW)  # type: ignore[arg-type]
    assert account.paused_until == NOW + timedelta(hours=24)
    db, account = held_account()
    apply_spam_check(db, account, SpamCheck(SpamStatus.UNKNOWN, None, "no reply"), "publish", NOW)  # type: ignore[arg-type]
    assert account.paused_until == NOW + timedelta(hours=6) and account.last_error == spam.SUSPECTED


def test_free_releases_only_spam_hold() -> None:
    db, account = held_account()
    free = SpamCheck(SpamStatus.FREE, None, FREE_EN)
    assert apply_spam_check(db, account, free, "publish", NOW)  # type: ignore[arg-type]
    assert account.status == AccountStatus.ACTIVE and account.paused_until is None and account.bad_request_streak == 0
    flood = TgAccount(id=2, status=AccountStatus.PAUSED, paused_until=NOW + timedelta(hours=1), last_error="FLOOD_WAIT")
    assert not apply_spam_check(db, flood, free, "activity", NOW)  # type: ignore[arg-type]
    assert flood.status == AccountStatus.PAUSED and flood.paused_until == NOW + timedelta(hours=1)  # FloodWait stays


def test_free_ends_the_pause_after_peer_flood() -> None:
    """PeerFlood pauses the account for 24 h and asks SpamBot; "free" returns it to work (ADR-019)."""
    db = FakeDB()
    for code in ("PEER_FLOOD", "ACCOUNT_RESTRICTED"):
        account = TgAccount(id=1, status=AccountStatus.PAUSED, paused_until=NOW + timedelta(hours=24), last_error=code)
        assert apply_spam_check(db, account, SpamCheck(SpamStatus.FREE, None, FREE_EN), "publish", NOW)  # type: ignore[arg-type]
        assert (account.status, account.paused_until, account.last_error) == (AccountStatus.ACTIVE, None, None)
        assert db.added[-1].data == {"old": "paused", "new": "active", "reason": "spambot_free", "cause": code}


def test_flood_check_delay_and_recheck(monkeypatch) -> None:
    settings = spam.get_settings()
    monkeypatch.setattr(settings, "spam_check_flood_min_seconds", 60)
    assert not spam.flood_needs_check(None) and not spam.flood_needs_check(59)
    assert spam.flood_needs_check(120)
    monkeypatch.setattr(settings, "spam_check_on_flood_wait", False)
    assert not spam.flood_needs_check(3600)

    account = TgAccount(id=1, spam_status=SpamStatus.FREE, spam_checked_at=NOW - timedelta(hours=1))
    assert not spam.should_ask(account, "publish_flood", NOW)  # free an hour ago: FloodWait alone does not re-ask
    assert spam.should_ask(account, "publish", NOW)  # a spam suspicion always asks
    assert spam.should_ask(account, "publish_flood", NOW + timedelta(hours=6))
    assert spam.should_ask(TgAccount(id=2), "join_flood", NOW)  # never checked


def test_free_after_flood_wait_retries_soon() -> None:
    db = FakeDB()
    account = TgAccount(
        id=1, status=AccountStatus.PAUSED, paused_until=NOW + timedelta(hours=20), last_error="FLOOD_WAIT"
    )
    apply_spam_check(db, account, SpamCheck(SpamStatus.FREE, None, FREE_EN), "publish_flood", NOW)  # type: ignore[arg-type]
    assert account.status == AccountStatus.PAUSED and account.paused_until == NOW + timedelta(minutes=5)
    short = TgAccount(
        id=2, status=AccountStatus.PAUSED, paused_until=NOW + timedelta(minutes=2), last_error="FLOOD_WAIT"
    )
    apply_spam_check(db, short, SpamCheck(SpamStatus.FREE, None, FREE_EN), "join_flood", NOW)  # type: ignore[arg-type]
    assert short.paused_until == NOW + timedelta(minutes=2)  # never extended
    other = TgAccount(
        id=3, status=AccountStatus.PAUSED, paused_until=NOW + timedelta(hours=20), last_error="FLOOD_WAIT"
    )
    apply_spam_check(db, other, SpamCheck(SpamStatus.FREE, None, FREE_EN), "manual", NOW)  # type: ignore[arg-type]
    assert other.paused_until == NOW + timedelta(hours=20)  # only checks caused by a FloodWait shorten it


def test_limited_never_shortens_flood_wait_pause() -> None:
    db = FakeDB()
    long_flood = NOW + timedelta(days=30)
    account = TgAccount(id=1, status=AccountStatus.PAUSED, paused_until=long_flood, last_error="FLOOD_WAIT")
    apply_spam_check(db, account, SpamCheck(SpamStatus.LIMITED, NOW + timedelta(days=2), ""), "publish_flood", NOW)  # type: ignore[arg-type]
    assert account.paused_until == long_flood and account.last_error == spam.BLOCKED
    peer_flood = TgAccount(id=2, status=AccountStatus.PAUSED, paused_until=NOW + timedelta(hours=24),
                           last_error="PEER_FLOOD")  # fmt: skip
    apply_spam_check(db, peer_flood, SpamCheck(SpamStatus.LIMITED, NOW + timedelta(hours=3), ""), "publish", NOW)  # type: ignore[arg-type]
    assert peer_flood.paused_until == NOW + timedelta(hours=3)  # our 24 h guess is replaced by SpamBot's date


# ---- "blocked for violations of the Terms of Service" (live answer 2026-11-11) ----

BLOCKED_EN = (
    "Your account was blocked for violations of the Telegram Terms of Service based on user reports confirmed by "
    "our moderators."
)


def test_a_blocked_answer_is_recognised_in_several_languages() -> None:
    assert parse_spambot_reply(BLOCKED_EN).status == SpamStatus.BLOCKED  # it used to be "unknown": nothing changed
    assert parse_spambot_reply("Ваш аккаунт заблокирован за нарушение Условий использования Telegram.").status == (
        SpamStatus.BLOCKED
    )
    assert parse_spambot_reply("Ваш акаунт заблоковано за порушення умов використання.").status == SpamStatus.BLOCKED
    assert parse_spambot_reply("Your account has been frozen.").status == SpamStatus.BLOCKED
    assert parse_spambot_reply(FREE_EN).status == SpamStatus.FREE
    assert parse_spambot_reply(LIMITED_EN).status == SpamStatus.LIMITED  # a limit stays a limit


def test_a_blocked_account_is_paused_for_long_and_free_lifts_it() -> None:
    db = FakeDB()
    account = TgAccount(id=1, status=AccountStatus.ACTIVE)
    apply_spam_check(db, account, parse_spambot_reply(BLOCKED_EN), "manual", NOW)  # type: ignore[arg-type]
    assert (account.status, account.last_error, account.spam_status) == (
        AccountStatus.PAUSED, spam.TG_BLOCKED, SpamStatus.BLOCKED)  # fmt: skip
    assert account.paused_until == NOW + timedelta(days=7)
    assert db.added[-1].data == {"old": "active", "new": "paused", "reason": "spambot_blocked"}
    assert apply_spam_check(db, account, SpamCheck(SpamStatus.FREE, None, FREE_EN), "manual", NOW)  # type: ignore[arg-type]
    assert (account.status, account.paused_until, account.last_error) == (AccountStatus.ACTIVE, None, None)


# ---- the AI reads what the keywords miss (2026-11-11) ----


def fake_ai(answer: dict):
    import json
    from types import SimpleNamespace

    calls: list[dict] = []

    async def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(answer))], stop_reason="end_turn", model="m",
            usage=SimpleNamespace(input_tokens=200, output_tokens=10, cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0),
        )  # fmt: skip

    return SimpleNamespace(messages=SimpleNamespace(create=create)), calls


PERSIAN_BLOCKED = "حساب کاربری شما به دلیل نقض شرایط خدمات تلگرام مسدود شده است."


async def test_the_ai_reads_an_answer_in_a_language_the_keywords_do_not_know() -> None:
    from app.services.telegram.spam_ai import classify_spambot_reply

    assert parse_spambot_reply(PERSIAN_BLOCKED).status == SpamStatus.UNKNOWN  # no keywords for it
    client, calls = fake_ai({"status": "blocked", "until": ""})
    check, usage, model = await classify_spambot_reply(PERSIAN_BLOCKED, client=client)  # type: ignore[arg-type]
    assert (check.status, check.until, check.text, usage.output_tokens) == (
        SpamStatus.BLOCKED,
        None,
        PERSIAN_BLOCKED,
        10,
    )
    assert PERSIAN_BLOCKED in calls[0]["messages"][0]["content"]

    client, _ = fake_ai({"status": "limited", "until": "2026-11-25T14:35:00Z"})
    check, _, _ = await classify_spambot_reply("…", client=client)  # type: ignore[arg-type]
    assert check.status == SpamStatus.LIMITED and check.until == datetime(2026, 11, 25, 14, 35, tzinfo=UTC)
    client, _ = fake_ai({"status": "limited", "until": "soon"})  # not a date: no end
    assert (await classify_spambot_reply("…", client=client))[0].until is None  # type: ignore[arg-type]


async def test_the_worker_asks_the_ai_only_for_unrecognised_answers_and_survives_its_failure(monkeypatch) -> None:
    import asyncio

    from app.services.ai.generator import AiError, Usage
    from app.workers import tg_worker

    ctx = {"ai_semaphore": asyncio.Semaphore(1)}
    db, account = FakeDB(), TgAccount(id=1, user_id=5, status=AccountStatus.ACTIVE)

    async def blocked(text):
        return SpamCheck(SpamStatus.BLOCKED, None, text), Usage(input_tokens=200, output_tokens=10), "m"

    monkeypatch.setattr(tg_worker, "classify_spambot_reply", blocked)
    check = await tg_worker._spam_check_by_ai(ctx, db, account, SpamCheck(SpamStatus.UNKNOWN, None, PERSIAN_BLOCKED))
    assert (check.status, check.by_ai) == (SpamStatus.BLOCKED, True)
    assert db.added[-1].kind == "spam_check" and db.added[-1].user_id == 5  # recorded, not in the plan's AI limit
    apply_spam_check(db, account, check, "manual", NOW)  # type: ignore[arg-type]
    assert account.status == AccountStatus.PAUSED and account.last_error == spam.TG_BLOCKED
    assert db.added[-2].type == AccountEventType.SPAM_CHECK and db.added[-2].data["by_ai"] is True  # seen in the log

    async def down(text):
        raise AiError("AI_UNAVAILABLE", "no")

    monkeypatch.setattr(tg_worker, "classify_spambot_reply", down)
    unknown = SpamCheck(SpamStatus.UNKNOWN, None, PERSIAN_BLOCKED)
    assert await tg_worker._spam_check_by_ai(ctx, FakeDB(), account, unknown) is unknown  # stays unknown, no crash
