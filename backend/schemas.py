"""Pydantic contracts for API requests and responses."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KeyPoint(StrictModel):
    rank: int = Field(ge=1, le=8)
    text: str = Field(min_length=5, max_length=1200)
    importance: Literal["high", "medium", "low"] = "medium"


class ActionItem(StrictModel):
    type: Literal["date", "number", "warning", "task", "other"] = "other"
    text: str = Field(min_length=2, max_length=1200)
    importance: Literal["critical", "important", "informational"] = "important"


class ReadingMetrics(StrictModel):
    word_count: int = Field(ge=0)
    reading_time_minutes: int = Field(ge=0)
    estimated_time_saved_minutes: int = Field(ge=0)
    complexity_score: int = Field(ge=1, le=10)
    complexity_label: Literal["Simple", "Moderate", "Advanced"]


class AnalysisResult(StrictModel):
    executive_summary: str = Field(min_length=10, max_length=4000)
    key_points: list[KeyPoint] = Field(min_length=5, max_length=8)
    action_items: list[ActionItem] = Field(max_length=20)
    topic_tags: list[str] = Field(min_length=1, max_length=12)
    metrics: ReadingMetrics


class DocumentResponse(StrictModel):
    id: str
    title: str
    source_type: Literal["pdf", "image", "url", "text"]
    source_name: str
    source_url: str | None = None
    created_at: datetime
    result: AnalysisResult

    model_config = ConfigDict(from_attributes=True, extra="forbid")


class HistoryItem(StrictModel):
    id: str
    title: str
    source_type: Literal["pdf", "image", "url", "text"]
    source_name: str
    created_at: datetime
    summary_preview: str


class ChatRequest(StrictModel):
    question: str = Field(min_length=2, max_length=2000)

    @field_validator("question")
    @classmethod
    def clean_question(cls, value: str) -> str:
        return value.strip()


class ChatMessageResponse(StrictModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True, extra="forbid")


class ChatResponse(StrictModel):
    answer: str
    messages: list[ChatMessageResponse]


class URLAnalysisRequest(StrictModel):
    url: HttpUrl


class TextAnalysisRequest(StrictModel):
    title: str = Field(default="Pasted notes", min_length=1, max_length=200)
    text: str = Field(min_length=30, max_length=500_000)


class HealthResponse(StrictModel):
    status: Literal["ok"]
    provider: str
    llm_enabled: bool
    max_upload_mb: int
