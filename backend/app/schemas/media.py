from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.schemas.common import ApiModel

MediaKind = Literal["photo", "video", "document", "audio", "animation"]


class MediaOut(ApiModel):
    id: int
    kind: MediaKind
    filename: str
    mime_type: str
    size: int
    created_at: datetime
    used_in_posts: int = 0  # the file cannot be deleted while it is used


class UploadFailure(BaseModel):
    filename: str
    code: str  # EMPTY_FILE / UPLOAD_TOO_BIG
    params: dict[str, int] = {}


class UploadResult(BaseModel):
    """Files that were stored (a file the user already has comes back as the existing one) and files that were not."""

    items: list[MediaOut]
    failed: list[UploadFailure]
