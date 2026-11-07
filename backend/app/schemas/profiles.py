from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.models.enums import AccountStatus, ProfileBatchStatus, ProfileItemStatus
from app.schemas.common import ApiModel

ProfileField = Literal["first_name", "last_name", "bio", "username"]
VariableName = Annotated[str, StringConstraints(pattern=r"^\w{1,32}$")]


class ProfileTemplates(BaseModel):
    """Templates per field; a field left empty is not changed. Variables: {n} (number in the batch), {first_name},
    {username} (current) and your own ({brand}, {city} …)."""

    first_name: str | None = Field(default=None, max_length=300)
    last_name: str | None = Field(default=None, max_length=300)
    bio: str | None = Field(default=None, max_length=600)
    username: str | None = Field(default=None, max_length=100)


class AiProfileIn(BaseModel):
    description: str = Field(min_length=1, max_length=3000, description="Who the accounts are: brand, role, tone")
    language: str | None = Field(
        default=None, max_length=32, description="Language of names and bio; empty = of the text"
    )
    with_username: bool = False


class BatchCreate(BaseModel):
    account_ids: list[int] = Field(min_length=1, max_length=500)
    templates: ProfileTemplates = Field(default_factory=ProfileTemplates)
    variables: dict[VariableName, str] = Field(default_factory=dict, max_length=30)
    ai: AiProfileIn | None = Field(default=None, description="Fill names and bio by AI (instead of templates)")
    avatar_media_ids: list[int] = Field(default_factory=list, max_length=100, description="Photos, handed out in turn")
    note: str | None = Field(default=None, max_length=255)


class ItemUpdate(BaseModel):
    """Only the fields that are sent change. null = keep the account's current value; "" clears last name, bio or
    username."""

    first_name: str | None = Field(default=None, max_length=300)
    last_name: str | None = Field(default=None, max_length=300)
    bio: str | None = Field(default=None, max_length=600)
    username: str | None = Field(default=None, max_length=100)
    avatar_media_id: int | None = None


class ItemProblemOut(BaseModel):
    field: str  # a profile field or "account"
    code: Literal["EMPTY", "TOO_LONG", "BAD_FORMAT", "VARIABLE", "NOT_ACTIVE"]
    limit: int | None = None


class ItemOut(BaseModel):
    id: int
    account_id: int
    account_name: str
    account_username: str | None
    account_first_name: str | None  # as the panel knows it now
    account_status: AccountStatus
    is_premium: bool
    bio_limit: int
    status: ProfileItemStatus
    first_name: str | None
    last_name: str | None
    bio: str | None
    username: str | None
    avatar_media_id: int | None
    old_first_name: str | None
    old_last_name: str | None
    old_bio: str | None
    old_username: str | None
    scheduled_at: datetime | None
    applied_at: datetime | None
    attempts: int
    error_code: str | None
    error_text: str | None
    problems: list[ItemProblemOut]  # only for a draft


class BatchOut(ApiModel):
    id: int
    status: ProfileBatchStatus
    note: str | None
    reverts_batch_id: int | None
    reverted_by_batch_id: int | None
    created_at: datetime
    fields: list[str]  # what the batch changes: profile fields and "avatar"
    total: int
    pending: int
    done: int
    failed: int
    skipped: int
    warnings: int  # done, but with a code (e.g. the username was taken)
    can_rollback: bool


class BatchDetail(BatchOut):
    items: list[ItemOut]
    problems_count: int
