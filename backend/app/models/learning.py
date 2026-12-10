"""Post-exam review, personal practice and teacher-approved lesson summaries."""
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base


class ReviewRequest(Base):
    __tablename__ = 'learning_review_requests'
    __table_args__ = (
        CheckConstraint("kind IN ('GRADE','PROCTOR')", name='ck_learning_review_kind'),
        CheckConstraint("status IN ('PENDING','ACCEPTED','REJECTED')", name='ck_learning_review_status'),
        CheckConstraint("(kind = 'GRADE' AND question_id IS NOT NULL AND event_id IS NULL) OR (kind = 'PROCTOR' AND event_id IS NOT NULL AND question_id IS NULL)", name='ck_learning_review_target'),
        UniqueConstraint('attempt_id', 'question_id', name='uq_learning_grade_review'),
        UniqueConstraint('event_id', name='uq_learning_event_review'),
        Index('idx_learning_review_queue', 'status', 'created_at'),
    )
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey('exam_attempts.id', ondelete='CASCADE'), index=True)
    question_id: Mapped[UUID | None] = mapped_column(ForeignKey('questions.id', ondelete='RESTRICT'))
    event_id: Mapped[UUID | None] = mapped_column(ForeignKey('detection_events.id', ondelete='CASCADE'))
    kind: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str] = mapped_column(String(4000))
    status: Mapped[str] = mapped_column(String(12), default='PENDING')
    response: Mapped[str | None] = mapped_column(String(4000))
    previous_points: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    revised_points: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    reviewed_by: Mapped[UUID | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NotebookNote(Base):
    __tablename__ = 'learning_notebook_notes'
    student_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    question_id: Mapped[UUID] = mapped_column(ForeignKey('questions.id', ondelete='CASCADE'), primary_key=True)
    note: Mapped[str] = mapped_column(String(2000), default='')
    mastered: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PracticeSession(Base):
    __tablename__ = 'learning_practice_sessions'
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    student_id: Mapped[UUID] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    # Only references are retained; answer keys are re-authorized on every read.
    items: Mapped[Any] = mapped_column(JSON)
    responses: Mapped[Any | None] = mapped_column(JSON)
    correct_count: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RecordingSummary(Base):
    __tablename__ = 'recording_summaries'
    __table_args__ = (CheckConstraint("status IN ('PROCESSING','DRAFT','PUBLISHED','FAILED')", name='ck_recording_summary_status'),)
    recording_id: Mapped[UUID] = mapped_column(ForeignKey('class_recordings.id', ondelete='CASCADE'), primary_key=True)
    status: Mapped[str] = mapped_column(String(12), default='DRAFT')
    version: Mapped[int] = mapped_column(Integer, default=1)
    job_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    transcript: Mapped[str | None] = mapped_column(Text)
    content: Mapped[Any | None] = mapped_column(JSON)
    source: Mapped[str] = mapped_column(String(16), default='recording')
    error_message: Mapped[str | None] = mapped_column(String(500))
    updated_by: Mapped[UUID | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
