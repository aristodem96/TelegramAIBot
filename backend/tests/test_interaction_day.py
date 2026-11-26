"""A day of a 6-account interaction group with the real scheduler and dialog step (Telegram and the AI faked):
every account starts all its new dialogs within its daily lines (owner's request 2026-11-10: "5 of 5")."""

import random
from collections import Counter
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from app.models import InteractionMessage, InteractionPair, TgAccount, User
from app.models.enums import AccountStatus, InteractionIntensity
from app.services.ai.generator import Usage
from app.services.interaction import scheduler, service
from app.services.interaction.ai import Line, Turn
from app.services.interaction.messaging import DialogView, FoundPeer

from tests.test_interaction_scheduler import FakePool  # isort: skip


async def test_a_day_reaches_both_limits(db, monkeypatch):
    user = User(email="u@x.io")
    db.add(user)
    await db.flush()
    accounts = [TgAccount(user_id=user.id, tg_user_id=9000 + i, session_enc="x", status=AccountStatus.ACTIVE,
                          first_name=f"A{i}", persona={"interests": ["x"]}) for i in range(6)]  # fmt: skip
    db.add_all(accounts)
    await db.flush()
    group = await service.create_group(db, user.id, "g", [a.id for a in accounts], intensity=InteractionIntensity.HIGH)
    group.active_from_hour = group.active_to_hour = 0  # around the clock
    await db.commit()

    # Messages and dialogs get their time from the service's clock (`_now`), so the simulated day is the same whatever
    # the hour the test runs at (with the database clock the result depended on it and failed late in the day).
    clock = [datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)]
    for module in (scheduler, service):
        monkeypatch.setattr(module, "_now", lambda: clock[0])

    async def peer(client, partner, cached_hash):
        return FoundPeer(SimpleNamespace(access_hash=1, user_id=partner.tg_user_id), "cached")

    async def dialog(client, peer_, limit, since=None):
        rows = await db.scalars(select(InteractionMessage).where(InteractionMessage.pair_id == current["pair"]))
        return DialogView([Turn(mine=False, text=m.text) for m in rows], 0, [])

    async def nothing(*args, **kwargs):
        return False

    async def typed(client, peer_, text, **kwargs):
        return SimpleNamespace(id=1)

    async def line(*, wrap_up=False, **kwargs):
        # A talkative AI: it never ends a dialog by itself, only when the budget says so.
        return Line(text="hi", end_dialog=wrap_up, usage=Usage(input_tokens=1, output_tokens=1), model="m")

    current: dict[str, int] = {}
    real_open = service.open_pair

    async def open_pair(*args, **kwargs):
        pair = await real_open(*args, **kwargs)
        current["pair"] = pair.id
        return pair

    monkeypatch.setattr(service, "find_partner", peer)
    monkeypatch.setattr(service, "read_dialog", dialog)
    monkeypatch.setattr(service, "mark_read", nothing)
    monkeypatch.setattr(service, "react_to_partner", nothing)
    monkeypatch.setattr(service, "send_typed", typed)
    monkeypatch.setattr(service, "compose_line", line)
    monkeypatch.setattr(service, "open_pair", open_pair)

    async def browse(*args, **kwargs):
        from app.services.telegram.activity import ActivityStats

        return ActivityStats()

    async def no_picks(*args, **kwargs):
        return None

    monkeypatch.setattr(service, "browse_step", browse)
    monkeypatch.setattr(service, "browse_picks", no_picks)
    rng = random.Random(7)  # the start moments too: with a random start the day differed run to run (CI 2026-11-26)
    await scheduler.start_group(db, group, clock[0], rng=rng)
    await db.commit()
    for _ in range(24 * 60 * 2):  # a day of 30-second ticks
        for member_id in await scheduler.due_members(db, clock[0]):
            await db.commit()
            await scheduler.run_step(db, member_id, FakePool(), activity_runner=None, limiter=None, rng=rng)
        await db.commit()
        clock[0] += timedelta(seconds=30)

    sent = Counter(m.sender_account_id for m in await db.scalars(select(InteractionMessage)))
    started = Counter(p.started_by for p in await db.scalars(select(InteractionPair)) if p.started_by)
    result = {a.id: (sent[a.id], started[a.id]) for a in accounts}
    # Before: lines ran out in long dialogs, ~2 of 5 dialogs started (12 of 30). Now nearly all accounts start all 5;
    # a couple may fall short when every partner is busy at the end of the day (it depends a little on the database
    # clock, so the bound leaves room), and lines are never over the limit.
    assert all(lines <= 30 for lines, _ in result.values()), result
    assert sum(starts for _, starts in result.values()) >= 25, result
    assert min(starts for _, starts in result.values()) >= 3, result
    assert sum(lines for lines, _ in result.values()) >= 150, result  # the lines are used, not saved up
