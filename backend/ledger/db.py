from datetime import UTC, datetime
from datetime import date as DateValue
from decimal import Decimal
from typing import ClassVar

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def utcnow():
    return datetime.now(UTC)


class Entry(Base):
    __tablename__ = "entries"
    __table_args__: ClassVar[dict] = {"sqlite_autoincrement": True}
    id: Mapped[int] = mapped_column(primary_key=True)
    merchant: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(String(500))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    currency: Mapped[str | None] = mapped_column(String(3))
    date: Mapped[DateValue | None] = mapped_column(Date)
    category: Mapped[str | None] = mapped_column(String(100))
    card: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(30), default="unknown")
    kind: Mapped[str] = mapped_column(String(30), default="payment")
    source_url: Mapped[str | None] = mapped_column(Text)
    needs_review: Mapped[bool] = mapped_column(default=True)
    locked_fields: Mapped[list] = mapped_column(JSON, default=list)
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[str] = mapped_column(String(300), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id"))
    source_url: Mapped[str | None] = mapped_column(Text)
    extracted: Mapped[dict] = mapped_column(JSON)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class CategoryRule(Base):
    __tablename__ = "category_rules"
    merchant: Mapped[str] = mapped_column(String(200), primary_key=True)
    category: Mapped[str] = mapped_column(String(100))


class EntryAlias(Base):
    __tablename__ = "entry_aliases"
    old_id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("entries.id"))


class EntryChange(Base):
    """What an entry looked like before a change, who made it and why.

    Entry ids are not foreign keys because a merge removes its source entry.
    """

    __tablename__ = "entry_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    operation_id: Mapped[str | None] = mapped_column(String(200), unique=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(20))
    actor: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(1000))
    entry_id: Mapped[int] = mapped_column(index=True)
    source_id: Mapped[int | None] = mapped_column(index=True)
    before: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
