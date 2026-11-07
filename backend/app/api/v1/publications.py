from fastapi import APIRouter

from app.api.deps import CurrentUser, Db, get_owned_or_404
from app.models import Publication
from app.schemas.posts import PublicationOut

router = APIRouter(prefix="/publications", tags=["publications"])


@router.get("/{publication_id}")
async def get_publication(publication_id: int, user: CurrentUser, db: Db) -> PublicationOut:
    """One publication (a test send, a campaign send): its status and, if it failed, the error code."""
    return PublicationOut.model_validate(await get_owned_or_404(db, Publication, publication_id, user.id))
