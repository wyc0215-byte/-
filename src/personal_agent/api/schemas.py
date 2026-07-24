"""Pydantic request and response schemas."""

from typing import Literal

from pydantic import BaseModel, Field


class MessageCreate(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)
    message_id: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=64_000)


class MessageResponse(BaseModel):
    run_id: str
    session_id: str
    content: str
    status: Literal["completed"] = "completed"


class MemoryCreate(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    key: str = Field(min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=4096)


class UserAction(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
