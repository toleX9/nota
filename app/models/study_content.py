"""
app/models/study_content.py

Document-scoped generated content:
  - Summary
  - Quiz + QuizQuestion + QuizAttempt
  - StudyGuide

Every record has a document_id FK — no orphaned content.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Optional
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _uuid() -> str:
    return str(uuid4())


# ── Summary ────────────────────────────────────────────────────────────────────

class Summary(Base):
    __tablename__ = "summaries"

    id:          Mapped[str]           = mapped_column(String(36), primary_key=True, default=_uuid)
    document_id: Mapped[str]           = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), unique=True, index=True, nullable=False
    )
    user_id:     Mapped[str]           = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    overview:         Mapped[str]           = mapped_column(Text, nullable=False, default="")
    # Stored as JSON arrays serialised to Text
    key_concepts_json:    Mapped[str]  = mapped_column(Text, nullable=False, default="[]")
    important_facts_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    exam_tips_json:       Mapped[str]  = mapped_column(Text, nullable=False, default="[]")
    created_at:   Mapped[datetime]     = mapped_column(DateTime(timezone=True), server_default=func.now())

    document = relationship("Document", backref="summary_record", uselist=False)
    user     = relationship("User",     backref="summaries")

    @property
    def key_concepts(self) -> list[str]:
        return json.loads(self.key_concepts_json or "[]")

    @key_concepts.setter
    def key_concepts(self, v: list[str]) -> None:
        self.key_concepts_json = json.dumps(v)

    @property
    def important_facts(self) -> list[str]:
        return json.loads(self.important_facts_json or "[]")

    @important_facts.setter
    def important_facts(self, v: list[str]) -> None:
        self.important_facts_json = json.dumps(v)

    @property
    def exam_tips(self) -> list[str]:
        return json.loads(self.exam_tips_json or "[]")

    @exam_tips.setter
    def exam_tips(self, v: list[str]) -> None:
        self.exam_tips_json = json.dumps(v)


# ── Quiz ───────────────────────────────────────────────────────────────────────

class Quiz(Base):
    __tablename__ = "quizzes"

    id:          Mapped[str]      = mapped_column(String(36), primary_key=True, default=_uuid)
    document_id: Mapped[str]      = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id:     Mapped[str]      = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    title:          Mapped[str]   = mapped_column(String(255), nullable=False, default="Quiz")
    question_count: Mapped[int]   = mapped_column(Integer, nullable=False, default=0)
    created_at:     Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    document  = relationship("Document",      backref="quizzes")
    user      = relationship("User",          backref="quizzes")
    questions = relationship("QuizQuestion",  back_populates="quiz",
                             cascade="all, delete-orphan", passive_deletes=True)
    attempts  = relationship("QuizAttempt",   back_populates="quiz",
                             cascade="all, delete-orphan", passive_deletes=True)


class QuizQuestion(Base):
    __tablename__ = "quiz_questions"

    id:            Mapped[str]           = mapped_column(String(36), primary_key=True, default=_uuid)
    quiz_id:       Mapped[str]           = mapped_column(
        String(36), ForeignKey("quizzes.id", ondelete="CASCADE"), index=True, nullable=False
    )
    question:      Mapped[str]           = mapped_column(Text, nullable=False)
    options_json:  Mapped[str]           = mapped_column(Text, nullable=False, default="[]")
    correct_index: Mapped[int]           = mapped_column(Integer, nullable=False, default=0)
    explanation:   Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    quiz = relationship("Quiz", back_populates="questions")

    @property
    def options(self) -> list[str]:
        return json.loads(self.options_json or "[]")

    @options.setter
    def options(self, v: list[str]) -> None:
        self.options_json = json.dumps(v)


class QuizAttempt(Base):
    __tablename__ = "quiz_attempts"

    id:          Mapped[str]      = mapped_column(String(36), primary_key=True, default=_uuid)
    quiz_id:     Mapped[str]      = mapped_column(
        String(36), ForeignKey("quizzes.id", ondelete="CASCADE"), index=True, nullable=False
    )
    document_id: Mapped[str]      = mapped_column(String(36), nullable=False)
    user_id:     Mapped[str]      = mapped_column(String(36), nullable=False)
    score:       Mapped[int]      = mapped_column(Integer, nullable=False, default=0)
    total:       Mapped[int]      = mapped_column(Integer, nullable=False, default=0)
    created_at:  Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    quiz = relationship("Quiz", back_populates="attempts")


# ── StudyGuide ─────────────────────────────────────────────────────────────────

class StudyGuide(Base):
    __tablename__ = "study_guides"

    id:          Mapped[str]           = mapped_column(String(36), primary_key=True, default=_uuid)
    document_id: Mapped[str]           = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), unique=True, index=True, nullable=False
    )
    user_id:     Mapped[str]           = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    key_concepts_json:    Mapped[str]           = mapped_column(Text, nullable=False, default="[]")
    definitions_json:     Mapped[str]           = mapped_column(Text, nullable=False, default="[]")
    important_facts_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    exam_questions_json:  Mapped[str]           = mapped_column(Text, nullable=False, default="[]")
    memory_aids_json:     Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at:   Mapped[datetime]     = mapped_column(DateTime(timezone=True), server_default=func.now())

    document = relationship("Document", backref="study_guide_record", uselist=False)
    user     = relationship("User",     backref="study_guides")

    def _get(self, attr: str) -> list:
        return json.loads(getattr(self, attr) or "[]")

    def _set(self, attr: str, v: list) -> None:
        setattr(self, attr, json.dumps(v))

    @property
    def key_concepts(self) -> list:    return self._get("key_concepts_json")
    @key_concepts.setter
    def key_concepts(self, v):         self._set("key_concepts_json", v)

    @property
    def definitions(self) -> list:     return self._get("definitions_json")
    @definitions.setter
    def definitions(self, v):          self._set("definitions_json", v)

    @property
    def important_facts(self) -> list: return self._get("important_facts_json")
    @important_facts.setter
    def important_facts(self, v):      self._set("important_facts_json", v)

    @property
    def exam_questions(self) -> list:  return self._get("exam_questions_json")
    @exam_questions.setter
    def exam_questions(self, v):       self._set("exam_questions_json", v)

    @property
    def memory_aids(self) -> list:     return self._get("memory_aids_json")
    @memory_aids.setter
    def memory_aids(self, v):          self._set("memory_aids_json", v)
