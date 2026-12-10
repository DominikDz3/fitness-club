from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db_models import GroupClassRow, ProcessedEventRow
from app.models import GroupClass, GroupClassCreate

SEED_CLASSES = [
    dict(id="C-001", name="Trening obwodowy", trainer_id="T-001",
         starts_at=datetime(2026, 11, 20, 18, 0), ends_at=datetime(2026, 11, 20, 19, 0),
         capacity=12, status="scheduled"),
    dict(id="C-002", name="Pilates", trainer_id="T-001",
         starts_at=datetime(2026, 11, 18, 17, 0), ends_at=datetime(2026, 11, 18, 18, 0),
         capacity=10, status="cancelled"),
]

ALLOWED_TRANSITIONS = {
    "scheduled": {"finished", "cancelled"},
    "finished": set(),
    "cancelled": set(),
}


class NotFound(LookupError):
    """Brak zasobu -> 404."""


class Conflict(ValueError):
    """Poprawne dane sprzeczne z aktualnym stanem -> 409."""


class ClassRepository:

    def __init__(self, sessions):
        self.sessions = sessions

    def seed(self):
        with self.sessions.begin() as db:
            if db.scalar(select(func.count()).select_from(GroupClassRow)) == 0:
                db.add_all([GroupClassRow(**data) for data in SEED_CLASSES])

    def list_classes(self) -> list[GroupClass]:
        with self.sessions() as db:
            rows = db.scalars(select(GroupClassRow).order_by(GroupClassRow.id)).all()
            return [GroupClass.model_validate(row) for row in rows]

    def get_class(self, class_id: str) -> GroupClass:
        with self.sessions() as db:
            return GroupClass.model_validate(self._class_row(db, class_id))

    def next_class_id(self) -> str:
        with self.sessions() as db:
            return self._next_id(db)

    def create_class(self, payload: GroupClassCreate, class_id: str) -> GroupClass:
        with self._unique_guard():
            with self.sessions.begin() as db:
                row = GroupClassRow(id=class_id, status="scheduled", **payload.model_dump())
                db.add(row)
                db.flush()
                result = GroupClass.model_validate(row)
        return result

    def check_status_change(self, class_id: str, new_status: str) -> GroupClass:
        with self.sessions() as db:
            row = self._class_row(db, class_id)
            if new_status not in ALLOWED_TRANSITIONS[row.status]:
                raise Conflict(f"Cannot change class status from '{row.status}' to '{new_status}'")
            return GroupClass.model_validate(row)


    def change_status(self, class_id: str, new_status: str) -> GroupClass:
        with self.sessions.begin() as db:
            row = self._class_row(db, class_id)
            if new_status not in ALLOWED_TRANSITIONS[row.status]:
                raise Conflict(f"Cannot change class status from '{row.status}' to '{new_status}'")
            row.status = new_status
            result = GroupClass.model_validate(row)
        return result

    # --- LAB5: zdarzenie BookingCreated z Booking Service ---

    def apply_booking_created(self, event_id: str, class_id: str, event_type: str) -> bool:

        try:
            with self.sessions.begin() as db:
                if db.get(ProcessedEventRow, event_id) is not None:
                    return False
                row = self._class_row(db, class_id)
                row.bookings_count += 1
                db.add(ProcessedEventRow(event_id=event_id, event_type=event_type,
                                         class_id=class_id, processed_at=datetime.now()))
            return True
        except IntegrityError:
            return False

    def processed_events_count(self) -> int:
        with self.sessions() as db:
            return db.scalar(select(func.count()).select_from(ProcessedEventRow))

    @staticmethod
    def _class_row(db, class_id: str) -> GroupClassRow:
        row = db.get(GroupClassRow, class_id)
        if row is None:
            raise NotFound("Class not found")
        return row

    @staticmethod
    def _next_id(db) -> str:
        ids = db.scalars(select(GroupClassRow.id)).all()
        numbers = [int(value.split("-")[1]) for value in ids]
        return f"C-{max(numbers, default=0) + 1:03d}"

    @staticmethod
    @contextmanager
    def _unique_guard():
        try:
            yield
        except IntegrityError as exc:
            if "UNIQUE constraint failed" in str(exc.orig):
                raise Conflict("Resource with this id already exists") from exc
            raise