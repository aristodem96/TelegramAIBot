from fastapi import APIRouter

from app.api.deps import CurrentUser, Db
from app.schemas.tasks import ActiveTaskOut
from app.services.active_tasks import active_tasks

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("/active")
async def get_active_tasks(user: CurrentUser, db: Db) -> list[ActiveTaskOut]:
    """Everything of the user that is running now (topic searches, collections of groups, joins, campaigns, bulk profile
    changes, imports), the newest first: the "Active tasks" block of the dashboard."""
    return await active_tasks(db, user.id)
