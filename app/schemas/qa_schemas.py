from __future__ import annotations
from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict


class AskRequest(BaseModel):
    document_id: str
    question: str
    session_id: Optional[str] = None


class SourceChunk(BaseModel):
    chunk_index: int
    text: str
    score: float
    document_id: str
    document_title: str


class AskResponse(BaseModel):
    session_id: str
    answer: str
    message_id: str
    sources: List[SourceChunk] = []


class MessageOut(BaseModel):
    id: str
    role: str
    content: str
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class SessionSummary(BaseModel):
    id: str
    document_id: str
    title: str
    created_at: datetime
    message_count: int
    model_config = ConfigDict(from_attributes=True)


class SessionDetail(BaseModel):
    id: str
    document_id: str
    title: str
    created_at: datetime
    messages: List[MessageOut]
    model_config = ConfigDict(from_attributes=True)
