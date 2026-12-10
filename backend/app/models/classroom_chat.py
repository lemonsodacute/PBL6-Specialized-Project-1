from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, LargeBinary, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base


class ClassroomChatMessage(Base):
    __tablename__ = 'classroom_chat_messages'
    __table_args__ = (
        UniqueConstraint('live_class_id', 'sequence', name='uq_classroom_chat_sequence'),
        UniqueConstraint('live_class_id', 'sender_id', 'client_id', name='uq_classroom_chat_retry'),
        CheckConstraint('file_size IS NULL OR (file_size > 0 AND file_size <= 10485760)', name='ck_classroom_chat_file_size'),
        Index('idx_classroom_chat_sender', 'sender_id'),
    )
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    live_class_id: Mapped[UUID] = mapped_column(ForeignKey('live_classes.id', ondelete='CASCADE'), nullable=False)
    sender_id: Mapped[UUID | None] = mapped_column(ForeignKey('users.id', ondelete='SET NULL'))
    sender_name: Mapped[str] = mapped_column(String(255), nullable=False)
    client_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    text: Mapped[str] = mapped_column(String(1000), nullable=False, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    file_name: Mapped[str | None] = mapped_column(String(180))
    file_type: Mapped[str | None] = mapped_column(String(120))
    file_size: Mapped[int | None] = mapped_column(BigInteger)
    # Keep documents private and transactional; history queries never load bytes.
    file_data: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
