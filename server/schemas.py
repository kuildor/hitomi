"""Pydantic models for request logging and stub responses."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class LoggedRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    timestamp: str
    mode: str
    method: str
    url: str
    path: str
    query: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    body_text: str = ""
    body_size: int = 0
    client: str = ""
