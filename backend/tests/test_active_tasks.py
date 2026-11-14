"""The "Active tasks" block of the dashboard: what the user has running, from every part of the service."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import (
    AccountImportBatch,
    AccountImportItem,
    Campaign,
    DiscoverySearch,
    GroupCollection,
    InteractionGroup,
    InteractionMember,
    JoinItem,
    JoinTask,
    PremiumOrder,
    ProfileBatch,
    ProfileItem,
    TgAccount,
    User,
)
from app.models.enums import (
    CampaignStatus,
    CollectionStatus,
    DiscoveryStatus,
    ImportItemStatus,
    InteractionGroupStatus,
    InteractionMemberStatus,
    JoinItemStatus,
    JoinTaskStatus,
    PremiumOrderStatus,
    ProfileBatchStatus,
    ProfileItemStatus,
)

NOW = datetime.now(UTC)


@pytest.fixture
async def world(db):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()
    acc = TgAccount(user_id=a.id, tg_user_id=1, session_enc=crypto.encrypt("S"))
    other = TgAccount(user_id=b.id, tg_user_id=2, session_enc=crypto.encrypt("S"))
    db.add_all([acc, other])
    await db.flush()

    def join_task(user, status=JoinTaskStatus.ACTIVE, links=("@one_group", "@two_group", "@three_group"), done=1):
        task = JoinTask(user_id=user.id, links=list(links), interval_seconds=1, status=status)
        for i, link in enumerate(links):
            task.items.append(JoinItem(account_id=acc.id if user is a else other.id, link=link, kind="username",
                                       status=JoinItemStatus.JOINED if i < done else JoinItemStatus.PENDING,
                                       scheduled_at=NOW))  # fmt: skip
        return task

    standalone, finished, foreign = join_task(a), join_task(a, JoinTaskStatus.DONE, done=3), join_task(b)
    lead_task, share_task = (
        join_task(a, links=("@lead_one", "@lead_two"), done=2),
        join_task(a, links=("t.me/addlist/x",), done=0),
    )
    db.add_all([standalone, finished, foreign, lead_task, share_task])
    await db.flush()

    searches = [
        DiscoverySearch(user_id=a.id, account_id=acc.id, topic="crypto", stage="measure", progress_done=12,
                        progress_total=40, status=DiscoveryStatus.RUNNING),
        DiscoverySearch(user_id=a.id, account_id=acc.id, topic="queued topic", status=DiscoveryStatus.QUEUED),
        DiscoverySearch(user_id=a.id, account_id=acc.id, topic="done", status=DiscoveryStatus.DONE),
        DiscoverySearch(user_id=b.id, account_id=other.id, topic="not mine", status=DiscoveryStatus.RUNNING),
    ]  # fmt: skip
    collections = [
        GroupCollection(user_id=a.id, topic="seo", lead_account_id=acc.id, account_ids=[acc.id], chats=[],
                        status=CollectionStatus.JOINING, join_task_id=lead_task.id),
        GroupCollection(user_id=a.id, topic="fitness", title="Fit", lead_account_id=acc.id, account_ids=[acc.id],
                        chats=[], status=CollectionStatus.SHARING, join_task_id=lead_task.id,
                        share_task_id=share_task.id),
        GroupCollection(user_id=a.id, topic="finished", lead_account_id=acc.id, account_ids=[acc.id], chats=[],
                        status=CollectionStatus.DONE),
    ]  # fmt: skip
    campaigns = [
        Campaign(user_id=a.id, name="Spring", status=CampaignStatus.ACTIVE, next_run_at=NOW + timedelta(hours=2)),
        Campaign(user_id=a.id, name="Paused", status=CampaignStatus.PAUSED),
        Campaign(user_id=b.id, name="Theirs", status=CampaignStatus.ACTIVE),
    ]  # fmt: skip
    applying = ProfileBatch(user_id=a.id, status=ProfileBatchStatus.APPLYING, note="New names")
    applying.items = [ProfileItem(account_id=acc.id, status=s) for s in
                      (ProfileItemStatus.DONE, ProfileItemStatus.PENDING, ProfileItemStatus.PENDING)]  # fmt: skip
    draft = ProfileBatch(user_id=a.id, status=ProfileBatchStatus.DRAFT)
    importing = AccountImportBatch(user_id=a.id)
    importing.items = [AccountImportItem(filename=f"{i}.session", status=s) for i, s in enumerate(
        (ImportItemStatus.PENDING, ImportItemStatus.PENDING, ImportItemStatus.DONE))]  # fmt: skip
    imported = AccountImportBatch(user_id=a.id)
    imported.items = [AccountImportItem(filename="done.session", status=ImportItemStatus.DONE)]
    running = InteractionGroup(user_id=a.id, name="Warm-up", status=InteractionGroupStatus.ACTIVE, started_at=NOW)
    running.members = [
        InteractionMember(
            account_id=acc.id, status=InteractionMemberStatus.ACTIVE, next_action_at=NOW + timedelta(minutes=5)
        )
    ]
    paused = InteractionGroup(user_id=a.id, name="Paused group", status=InteractionGroupStatus.PAUSED)
    foreign_group = InteractionGroup(user_id=b.id, name="Their group", status=InteractionGroupStatus.ACTIVE)
    orders = [
        PremiumOrder(user_id=a.id, account_id=acc.id, status=PremiumOrderStatus.VERIFICATION),
        PremiumOrder(user_id=a.id, account_id=acc.id, status=PremiumOrderStatus.PAID),  # done: not a task
        PremiumOrder(user_id=b.id, account_id=other.id, status=PremiumOrderStatus.PAYING),  # someone else's
    ]
    db.add_all(
        [
            *searches,
            *collections,
            *campaigns,
            applying,
            draft,
            importing,
            imported,
            running,
            paused,
            foreign_group,
            *orders,
        ]
    )
    await db.commit()

    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    headers = {"Authorization": f"Bearer {create_access_token(a.id, a.role)}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://t", headers=headers) as client:
        yield type("W", (), dict(c=client, a=a, b=b, db=db))


async def tasks(w):
    r = await w.c.get("/api/v1/tasks/active")
    assert r.status_code == 200, r.text
    return r.json()


def by_kind(items, kind):
    return [t for t in items if t["kind"] == kind]


async def test_only_what_is_running_and_only_the_users_own(world):
    items = await tasks(world)
    assert sorted(t["kind"] for t in items) == [
        "campaign",
        "collection",
        "collection",
        "import",
        "interaction",
        "join",
        "premium",
        "profile",
        "search",
        "search",
    ]
    assert "not mine" not in str(items) and "Theirs" not in str(items) and "Paused" not in str(items)
    assert "Their group" not in str(items) and "Paused group" not in str(items)
    assert (await world.c.get("/api/v1/tasks/active", headers={"Authorization": "Bearer bad"})).status_code == 401


async def test_a_search_shows_its_step_and_progress(world):
    searches = {t["title"]: t for t in by_kind(await tasks(world), "search")}
    running, queued = searches["crypto"], searches["queued topic"]
    assert (running["state"], running["stage"], running["done"], running["total"]) == ("running", "measure", 12, 40)
    assert running["to"] == f"/discovery?search={running['id']}"  # opens that very search, not an empty page
    assert queued["state"] == "queued" and queued["total"] is None  # no counter before it starts


async def test_a_collection_follows_the_task_that_runs_now_and_hides_its_own_joins(world):
    items = await tasks(world)
    collections = {t["title"]: t for t in by_kind(items, "collection")}
    assert (collections["seo"]["state"], collections["seo"]["done"], collections["seo"]["total"]) == ("joining", 2, 2)
    fit = collections["Fit"]  # sharing: the progress is the other accounts' task, not the lead's
    assert (fit["state"], fit["done"], fit["total"]) == ("sharing", 0, 1)
    joins = by_kind(items, "join")
    assert (
        len(joins) == 1 and joins[0]["title"] == "@one_group, @two_group +1"
    )  # the collections' joins are not listed twice
    assert (joins[0]["done"], joins[0]["total"], joins[0]["to"]) == (1, 3, "/joining")


async def test_campaigns_profiles_and_imports(world):
    items = await tasks(world)
    (campaign,) = by_kind(items, "campaign")
    assert (
        campaign["title"] == "Spring" and campaign["next_at"] is not None and campaign["to"].startswith("/campaigns/")
    )
    (profile,) = by_kind(items, "profile")
    assert (profile["title"], profile["done"], profile["total"]) == ("New names", 1, 3)
    (imp,) = by_kind(items, "import")
    assert (imp["done"], imp["total"], imp["to"]) == (1, 3, "/accounts")  # the finished import is not listed


async def test_each_user_sees_only_their_own(world):
    other = {"Authorization": f"Bearer {create_access_token(world.b.id, world.b.role)}"}
    r = await world.c.get("/api/v1/tasks/active", headers=other)
    kinds = sorted(t["kind"] for t in r.json())
    assert kinds == ["campaign", "interaction", "join", "premium", "search"]  # b has only its own five


async def test_a_running_interaction_group_and_an_open_premium_purchase_are_shown(world):
    items = await tasks(world)
    (group,) = by_kind(items, "interaction")
    assert (group["title"], group["state"], group["to"]) == ("Warm-up", "active", f"/interaction/{group['id']}")
    assert group["next_at"] is not None  # when its accounts act next
    (order,) = by_kind(items, "premium")
    assert order["state"] == "verification" and order["to"] == "/premium"  # waits for the bank: the user should see it
