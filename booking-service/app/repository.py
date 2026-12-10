from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db_models import BookingRow
from app.models import Booking, BookingCreate

ACTIVE_STATUSES = ("confirmed", "waitlisted")

# Dozwolone przejścia statusu: "cancelled" i "attended" są końcowe
ALLOWED_TRANSITIONS = {
    "confirmed": {"cancelled", "attended"},
    "waitlisted": {"cancelled"},
    "cancelled": set(),
    "attended": set(),
}

SEED_BOOKINGS = [
    dict(id="B-001", class_id="C-001", membership_id="M-001", status="confirmed",
         created_at=datetime(2026, 11, 15, 10, 0)),
    dict(id="B-002", class_id="C-001", membership_id="M-002", status="waitlisted",
         created_at=datetime(2026, 11, 15, 11, 0)),
    dict(id="B-003", class_id="C-001", membership_id="M-003", status="waitlisted",
         created_at=datetime(2026, 11, 15, 12, 0)),
    dict(id="B-004", class_id="C-002", membership_id="M-001", status="cancelled",
         created_at=datetime(2026, 11, 10, 9, 0)),
]

DUPLICATE_ACTIVE = "Member already has an active booking for this class"


class NotFound(LookupError):
    """Brak zasobu -> 404."""


class Conflict(ValueError):
    """Poprawne dane sprzeczne z aktualnym stanem -> 409."""


class BookingRepository:
    """Każda operacja ma własną sesję; sessions.begin() robi commit albo rollback przy wyjątku."""

    def __init__(self, sessions, now=datetime.now):
        self.sessions = sessions
        self.now = now

    def seed(self):
        with self.sessions.begin() as db:
            if db.scalar(select(func.count()).select_from(BookingRow)) == 0:
                db.add_all([BookingRow(**data) for data in SEED_BOOKINGS])

    def list_bookings(self, class_id: str | None = None, membership_id: str | None = None) -> list[Booking]:
        query = select(BookingRow).order_by(BookingRow.id)
        if class_id is not None:
            query = query.where(BookingRow.class_id == class_id)
        if membership_id is not None:
            query = query.where(BookingRow.membership_id == membership_id)
        with self.sessions() as db:
            return [Booking.model_validate(row) for row in db.scalars(query).all()]

    def get_booking(self, booking_id: str) -> Booking:
        with self.sessions() as db:
            return Booking.model_validate(self._row(db, booking_id))

    def waitlist(self, class_id: str) -> list[Booking]:
        with self.sessions() as db:
            return [Booking.model_validate(row) for row in self._waitlist_rows(db, class_id)]

    def create_booking(self, payload: BookingCreate, capacity: int) -> Booking:
        with self._unique_guard():
            with self.sessions.begin() as db:
                duplicate = db.scalar(
                    select(BookingRow.id)
                    .where(BookingRow.class_id == payload.class_id,
                           BookingRow.membership_id == payload.membership_id,
                           BookingRow.status.in_(ACTIVE_STATUSES))
                    .limit(1)
                )
                if duplicate is not None:
                    raise Conflict(DUPLICATE_ACTIVE)

                # Miejsce dostaje tylko ten, kto mieści się w limicie i nie omija kolejki.
                confirmed = db.scalar(
                    select(func.count()).select_from(BookingRow)
                    .where(BookingRow.class_id == payload.class_id, BookingRow.status == "confirmed")
                )
                has_queue = bool(self._waitlist_rows(db, payload.class_id))
                status = "confirmed" if confirmed < capacity and not has_queue else "waitlisted"
                row = BookingRow(id=self._next_id(db), status=status, created_at=self.now(),
                                 **payload.model_dump())
                db.add(row)
                db.flush()
                result = Booking.model_validate(row)
        return result

    def delete_booking(self, booking_id: str) -> None:
        with self.sessions.begin() as db:
            row = db.get(BookingRow, booking_id)
            if row is not None:
                db.delete(row)

    def cancel_booking(self, booking_id: str) -> tuple[Booking, str | None]:
        with self.sessions.begin() as db:
            row = self._row(db, booking_id)
            self._check_transition(row, "cancelled")

            promoted = None
            if row.status == "confirmed":
                queue = self._waitlist_rows(db, row.class_id)
                promoted = queue[0] if queue else None

            row.status = "cancelled"
            if promoted is not None:
                promoted.status = "confirmed"
            result = Booking.model_validate(row)
            promoted_id = promoted.id if promoted is not None else None
        return result, promoted_id

    def mark_attended(self, booking_id: str) -> Booking:
        with self.sessions.begin() as db:
            row = self._row(db, booking_id)
            self._check_transition(row, "attended")
            row.status = "attended"
            result = Booking.model_validate(row)
        return result

    @staticmethod
    def _row(db, booking_id: str) -> BookingRow:
        row = db.get(BookingRow, booking_id)
        if row is None:
            raise NotFound("Booking not found")
        return row

    @staticmethod
    def _waitlist_rows(db, class_id: str) -> list[BookingRow]:
        return list(db.scalars(
            select(BookingRow)
            .where(BookingRow.class_id == class_id, BookingRow.status == "waitlisted")
            .order_by(BookingRow.created_at, BookingRow.id)
        ).all())

    @staticmethod
    def _check_transition(row: BookingRow, new_status: str) -> None:
        if new_status not in ALLOWED_TRANSITIONS[row.status]:
            raise Conflict(f"Cannot change booking status from '{row.status}' to '{new_status}'")

    @staticmethod
    def _next_id(db) -> str:
        numbers = [int(booking_id.split("-")[1]) for booking_id in db.scalars(select(BookingRow.id)).all()]
        return f"B-{max(numbers, default=0) + 1:03d}"

    @staticmethod
    @contextmanager
    def _unique_guard():
        try:
            yield
        except IntegrityError as exc:
            message = str(exc.orig)
            if "UNIQUE constraint failed" not in message:
                raise
            if "bookings.class_id" in message:
                raise Conflict(DUPLICATE_ACTIVE) from exc
            raise Conflict("Booking with this id already exists") from exc