from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String, inspect, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class GroupClassRow(Base):
    __tablename__ = "group_classes"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="ck_classes_times"),
        CheckConstraint("capacity BETWEEN 1 AND 50", name="ck_classes_capacity"),
        CheckConstraint("status IN ('scheduled', 'finished', 'cancelled')", name="ck_classes_status"),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    trainer_id: Mapped[str] = mapped_column(String(16), index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    capacity: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    bookings_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ProcessedEventRow(Base):
    __tablename__ = "processed_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(50))
    class_id: Mapped[str] = mapped_column(String(16))
    processed_at: Mapped[datetime] = mapped_column(DateTime)


def upgrade_schema(engine) -> None:
    columns = {column["name"] for column in inspect(engine).get_columns("group_classes")}
    if "bookings_count" not in columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE group_classes ADD COLUMN bookings_count INTEGER NOT NULL DEFAULT 0"))
