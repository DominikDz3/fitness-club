from datetime import datetime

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


class NotFound(LookupError):
    """Brak zasobu -> 404."""


class Conflict(ValueError):
    """Poprawne dane sprzeczne z aktualnym stanem -> 409."""


class BookingStore:
    """Magazyn zapisów w pamięci procesu (LAB1). Wszystkie warunki są sprawdzane przed zmianą danych."""

    def __init__(self, now=datetime.now):
        self.now = now
        self.bookings = {data["id"]: Booking(**data) for data in SEED_BOOKINGS}

    def list_bookings(self, class_id: str | None = None, membership_id: str | None = None) -> list[Booking]:
        result = sorted(self.bookings.values(), key=lambda b: b.id)
        if class_id is not None:
            result = [b for b in result if b.class_id == class_id]
        if membership_id is not None:
            result = [b for b in result if b.membership_id == membership_id]
        return result

    def get_booking(self, booking_id: str) -> Booking:
        booking = self.bookings.get(booking_id)
        if booking is None:
            raise NotFound("Booking not found")
        return booking

    def waitlist(self, class_id: str) -> list[Booking]:
        waiting = [b for b in self.bookings.values()
                   if b.class_id == class_id and b.status == "waitlisted"]
        return sorted(waiting, key=lambda b: (b.created_at, b.id))

    def create_booking(self, payload: BookingCreate) -> Booking:
        if any(b.class_id == payload.class_id and b.membership_id == payload.membership_id
               and b.status in ACTIVE_STATUSES for b in self.bookings.values()):
            raise Conflict("Member already has an active booking for this class")

        # nikt nie może ominąć kolejki, jeśli na zajęcia czeka lista rezerwowa, nowy zapis trafia na jej koniec
        status = "waitlisted" if self.waitlist(payload.class_id) else "confirmed"
        booking = Booking(id=self._next_id(), status=status, created_at=self.now(),
                          **payload.model_dump())
        self.bookings[booking.id] = booking
        return booking

    def cancel_booking(self, booking_id: str) -> Booking:
        booking = self.get_booking(booking_id)
        self._check_transition(booking, "cancelled")

        # najpierw ustalamy, kto awansuje z listy rezerwowej, potem zmieniamy oba zapisy naraz
        promoted = None
        if booking.status == "confirmed":
            queue = self.waitlist(booking.class_id)
            promoted = queue[0] if queue else None

        cancelled = booking.model_copy(update={"status": "cancelled"})
        self.bookings[cancelled.id] = cancelled
        if promoted is not None:
            self.bookings[promoted.id] = promoted.model_copy(update={"status": "confirmed"})
        return cancelled

    def mark_attended(self, booking_id: str) -> Booking:
        booking = self.get_booking(booking_id)
        self._check_transition(booking, "attended")
        attended = booking.model_copy(update={"status": "attended"})
        self.bookings[attended.id] = attended
        return attended

    @staticmethod
    def _check_transition(booking: Booking, new_status: str) -> None:
        if new_status not in ALLOWED_TRANSITIONS[booking.status]:
            raise Conflict(f"Cannot change booking status from '{booking.status}' to '{new_status}'")

    def _next_id(self) -> str:
        numbers = [int(booking_id.split("-")[1]) for booking_id in self.bookings]
        return f"B-{max(numbers, default=0) + 1:03d}"