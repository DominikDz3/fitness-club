from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, Integer, String, inspect, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class MembershipRow(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        CheckConstraint("valid_to > valid_from", name="ck_memberships_dates"),
        CheckConstraint("type IN ('open', 'morning', 'gym_only')", name="ck_memberships_type"),
        CheckConstraint("status IN ('active', 'suspended', 'expired')", name="ck_memberships_status"),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    member_id: Mapped[str] = mapped_column(String(50), index=True)
    type: Mapped[str] = mapped_column(String(20))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20))
    suspended_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    sessions_booked: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ProcessedEventRow(Base):
    __tablename__ = "processed_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(50))
    membership_id: Mapped[str] = mapped_column(String(16))
    processed_at: Mapped[datetime] = mapped_column(DateTime)


def upgrade_schema(engine) -> None:
    columns = {column["name"] for column in inspect(engine).get_columns("memberships")}
    if "sessions_booked" not in columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE memberships ADD COLUMN sessions_booked INTEGER NOT NULL DEFAULT 0"))