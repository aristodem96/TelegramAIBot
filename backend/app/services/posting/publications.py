"""Manual actions on publications. Callers commit."""

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Post, Publication, TgAccount
from app.models.enums import AccountStatus, PublicationStatus
from app.services.errors import ServiceError

RETRYABLE_STATUSES = (PublicationStatus.FAILED, PublicationStatus.SKIPPED)


def publication_job_id(pub: Publication) -> str:
    # One job per publication attempt: arq ignores enqueue with an existing job id -> no duplicates.
    return f"publish:{pub.id}:{pub.attempts}:{int(pub.scheduled_at.timestamp())}"


class PublicationError(ServiceError):
    code = "PUBLICATION_ERROR"


async def retry_publication(db: AsyncSession, publication: Publication, now: datetime | None = None) -> Publication:
    """Queue a failed / skipped publication again for the same account, chat and post. The worker's next `tick` sends it
    (the attempt counter restarts, so earlier failures do not count against the new try)."""
    if publication.status not in RETRYABLE_STATUSES:
        raise PublicationError(
            "Only failed or skipped publications can be retried",
            code="PUBLICATION_NOT_RETRYABLE",
            kind="conflict",
            params={"status": publication.status.value},
        )
    post = await db.get(Post, publication.post_id)
    if post is None or post.is_blocked:
        raise PublicationError("The post is blocked by moderation", code="POST_BLOCKED", kind="conflict")
    account = await db.get(TgAccount, publication.account_id)
    if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        raise PublicationError("The sending account is not available", code="ACCOUNT_NOT_ACTIVE", kind="conflict")
    publication.status = PublicationStatus.PENDING
    publication.scheduled_at = now or datetime.now(UTC)
    publication.attempts = 0
    publication.error_code = None
    publication.error_text = None
    publication.sent_at = None
    await db.flush()
    return publication
