"""Samples of how loaded the server is (owner, admin area): the trend that says when to add disk, memory or cores."""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Float, Index, Integer, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ServerSample(Base):
    __tablename__ = "server_samples"
    __table_args__ = (Index("ix_server_samples_taken_at", "taken_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    disk_total: Mapped[int] = mapped_column(BigInteger)  # bytes
    disk_used: Mapped[int] = mapped_column(BigInteger)
    mem_total: Mapped[int | None] = mapped_column(BigInteger)
    mem_available: Mapped[int | None] = mapped_column(BigInteger)
    swap_total: Mapped[int | None] = mapped_column(BigInteger)
    swap_used: Mapped[int | None] = mapped_column(BigInteger)
    load1: Mapped[float | None] = mapped_column(Float)
    load15: Mapped[float | None] = mapped_column(Float)
    cpus: Mapped[int | None] = mapped_column(Integer)
    db_bytes: Mapped[int | None] = mapped_column(BigInteger)
    redis_bytes: Mapped[int | None] = mapped_column(BigInteger)
    accounts_active: Mapped[int | None] = mapped_column(Integer)  # what the load serves: connected accounts
