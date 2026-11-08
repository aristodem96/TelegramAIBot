from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import Admin, Db, client_ip
from app.api.errors import ApiError, NotFound
from app.models import StopWord, User
from app.schemas.admin import StopWordHit, StopWordIn, StopWordOut, StopWordTestIn, StopWordTestOut
from app.services.events import audit
from app.services.moderation.stopwords import find_in_content, normalize
from app.services.posting.formatting import FormatError, parse_html

router = APIRouter(prefix="/stop-words", tags=["admin"])


def _out(word: StopWord, email: str | None) -> StopWordOut:
    return StopWordOut(
        id=word.id, kind=word.kind, pattern=word.pattern, note=word.note, created_by=word.created_by,
        created_by_email=email, created_at=word.created_at,
    )  # fmt: skip


@router.get("")
async def list_stop_words(admin: Admin, db: Db) -> list[StopWordOut]:
    """The global list: posts with any of these are not saved and not sent."""
    rows = await db.execute(
        select(StopWord, User.email).outerjoin(User, User.id == StopWord.created_by).order_by(StopWord.id.desc())
    )
    return [_out(word, email) for word, email in rows]


@router.post("", status_code=201)
async def add_stop_word(body: StopWordIn, admin: Admin, db: Db, request: Request) -> StopWordOut:
    """A word or phrase (matched whole, any case) or a domain (any link to it).
    422 `INVALID_STOP_WORD`, 409 `STOP_WORD_EXISTS`."""
    pattern = normalize(body.kind, body.pattern)
    word = StopWord(kind=body.kind, pattern=pattern, note=(body.note or "").strip() or None, created_by=admin.id)
    if await db.scalar(select(StopWord.id).where(StopWord.kind == body.kind, StopWord.pattern == pattern)):
        raise ApiError(409, "STOP_WORD_EXISTS", "This stop word is already in the list", {"pattern": pattern})
    db.add(word)
    try:
        await db.flush()
    except IntegrityError as exc:  # added at the same moment by someone else
        raise ApiError(409, "STOP_WORD_EXISTS", "This stop word is already in the list", {"pattern": pattern}) from exc
    audit(
        db,
        admin.id,
        "admin.stop_word.add",
        "stop_word",
        word.id,
        ip=client_ip(request),
        kind=body.kind.value,
        pattern=pattern,
    )
    await db.commit()
    return _out(word, admin.email)


@router.delete("/{word_id}", status_code=204)
async def remove_stop_word(word_id: int, admin: Admin, db: Db, request: Request) -> None:
    word = await db.get(StopWord, word_id)
    if word is None:
        raise NotFound("Stop word")
    audit(
        db,
        admin.id,
        "admin.stop_word.remove",
        "stop_word",
        word.id,
        ip=client_ip(request),
        kind=word.kind.value,
        pattern=word.pattern,
    )
    await db.delete(word)
    await db.commit()


@router.post("/test")
async def test_text(body: StopWordTestIn, admin: Admin, db: Db) -> StopWordTestOut:
    """Which stop word, if any, a text would hit: to try the list before relying on it."""
    try:
        parsed = parse_html(body.html)
    except FormatError as exc:
        raise ApiError(422, "INVALID_POST_FORMAT", str(exc)) from exc
    hit = await find_in_content(db, parsed.text, parsed.entities)
    return StopWordTestOut(hit=StopWordHit(kind=hit.kind, pattern=hit.pattern) if hit else None)
