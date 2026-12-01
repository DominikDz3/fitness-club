from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class BookingRow(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("status IN ('confirmed', 'waitlisted', 'cancelled', 'attended')",
                        name="ck_bookings_status"),
        Index("uq_bookings_active_member_class", "class_id", "membership_id", unique=True,
              sqlite_where=text("status IN ('confirmed', 'waitlisted')")),
    )

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    class_id: Mapped[str] = mapped_column(String(16), index=True)
    membership_id: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime)