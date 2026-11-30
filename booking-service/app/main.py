from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.models import Booking, BookingCreate
from app.store import BookingStore, Conflict, NotFound

SERVICE_NAME = "booking-service"


def create_app(now=None) -> FastAPI:
    app = FastAPI(title="Booking Service", version="0.1.0")
    # Każda instancja aplikacji ma własny magazyn w pamięci (LAB1)
    app.state.store = BookingStore(now=now or (lambda: datetime.now().replace(microsecond=0)))

    @app.exception_handler(NotFound)
    def not_found_handler(request: Request, exc: NotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(Conflict)
    def conflict_handler(request: Request, exc: Conflict):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    def store(request: Request) -> BookingStore:
        return request.app.state.store

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": SERVICE_NAME}

    @app.get("/bookings", response_model=list[Booking])
    def list_bookings(request: Request, class_id: str | None = None, membership_id: str | None = None):
        return store(request).list_bookings(class_id=class_id, membership_id=membership_id)

    @app.get("/bookings/{booking_id}", response_model=Booking)
    def get_booking(booking_id: str, request: Request):
        return store(request).get_booking(booking_id)

    @app.post("/bookings", response_model=Booking, status_code=201)
    def create_booking(payload: BookingCreate, request: Request):
        return store(request).create_booking(payload)

    @app.patch("/bookings/{booking_id}/cancel", response_model=Booking)
    def cancel_booking(booking_id: str, request: Request):
        return store(request).cancel_booking(booking_id)

    @app.patch("/bookings/{booking_id}/attend", response_model=Booking)
    def mark_attended(booking_id: str, request: Request):
        return store(request).mark_attended(booking_id)

    @app.get("/classes/{class_id}/waitlist", response_model=list[Booking])
    def class_waitlist(class_id: str, request: Request):
        return store(request).waitlist(class_id)

    return app


app = create_app()