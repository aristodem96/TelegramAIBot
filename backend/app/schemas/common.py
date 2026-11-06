from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    """Base of response schemas: built straight from ORM objects."""

    model_config = ConfigDict(from_attributes=True)


class ErrorResponse(BaseModel):
    """The only error format of the API. `code` is stable (the panel translates it); `message` is a fallback."""

    code: str = Field(examples=["NOT_FOUND"])
    message: str
    params: dict[str, Any] = Field(default_factory=dict)


class Page[T](ApiModel):
    items: list[T]
    total: int
    limit: int
    offset: int
