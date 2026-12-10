import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app import db_models
from app.cache import JsonCache, make_redis
from app.database import Base, make_database
from app.eligibility import check_booking_allowed
from app.eureka import create_eureka_client
from app.messaging import BrokerUnavailableError, RabbitEventBroker
from app.models import Booking, BookingCreate
from app.repository import BookingRepository, Conflict, NotFound

SERVICE_NAME = "booking-service"

ROUTING_KEY = "booking.created"
EVENT_TYPE = "BookingCreated"


def booking_created_event(booking: Booking) -> dict:
    return {
        "event_id": f"evt-{uuid.uuid4().hex[:12]}",
        "event_type": EVENT_TYPE,
        "booking_id": booking.id,
        "class_id": booking.class_id,
        "membership_id": booking.membership_id,
        "status": booking.status,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }


def create_app(database_url=None, redis_client=None, now=None, eureka_client=None,
               event_broker=None) -> FastAPI:
    @asynccontextmanager
    async def storage_lifespan(app):
        engine, sessions = make_database(
            database_url or os.getenv("DATABASE_URL", "sqlite:///./booking.db")
        )
        client = None
        try:
            client = redis_client if redis_client is not None else make_redis(
                os.getenv("REDIS_URL", "redis://localhost:6379/0")
            )
            Base.metadata.create_all(engine)
            repository = BookingRepository(
                sessions, now=now or (lambda: datetime.now().replace(microsecond=0))
            )
            repository.seed()
            app.state.engine = engine
            app.state.redis = client
            app.state.repository = repository
            app.state.cache = JsonCache(
                client,
                prefix=os.getenv("CACHE_PREFIX", "lab2:fitness-club:booking-service"),
                ttl=int(os.getenv("CACHE_TTL_SECONDS", "60")),
                resource_name="booking",
            )
            yield
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                engine.dispose()

    eureka = eureka_client if eureka_client is not None else create_eureka_client("BOOKING-SERVICE", 8104)
    broker = event_broker if event_broker is not None else RabbitEventBroker()

    @asynccontextmanager
    async def lifespan(app):
        # baza i Redis -> rejestracja w Eurece -> obsługa żądań -> wyrejestrowanie -> zamknięcie bazy i Redis.
        async with storage_lifespan(app):
            app.state.eureka_client = eureka
            app.state.event_broker = broker
            await eureka.start()
            try:
                yield
            finally:
                try:
                    await eureka.stop()
                finally:
                    broker.close()


    app = FastAPI(title="Booking Service", version="0.3.0", lifespan=lifespan)

    @app.exception_handler(NotFound)
    def not_found_handler(request: Request, exc: NotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(Conflict)
    def conflict_handler(request: Request, exc: Conflict):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    def repo(request: Request) -> BookingRepository:
        return request.app.state.repository

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": SERVICE_NAME}

    @app.get("/bookings", response_model=list[Booking])
    def list_bookings(request: Request, class_id: str | None = None, membership_id: str | None = None):
        return repo(request).list_bookings(class_id=class_id, membership_id=membership_id)

    @app.get("/bookings/{booking_id}", response_model=Booking)
    def get_booking(booking_id: str, request: Request, response: Response):
        cache = request.app.state.cache
        cached, source = cache.get(booking_id)
        if cached is not None:
            response.headers["X-Cache"] = source
            return cached

        payload = repo(request).get_booking(booking_id).model_dump(mode="json")
        if source != "BYPASS" and not cache.put(booking_id, payload):
            source = "BYPASS"
        response.headers["X-Cache"] = source
        return payload

    @app.post("/bookings", response_model=Booking, status_code=201)
    async def create_booking(payload: BookingCreate, request: Request, response: Response):

        group_class = await check_booking_allowed(request.app.state.eureka_client, payload)
        booking = await run_in_threadpool(repo(request).create_booking, payload, group_class.capacity)

        event = booking_created_event(booking)
        try:
            await run_in_threadpool(request.app.state.event_broker.publish, ROUTING_KEY, event)
        except BrokerUnavailableError as exc:
            await run_in_threadpool(repo(request).delete_booking, booking.id)
            raise HTTPException(status_code=503, detail="RabbitMQ broker is unavailable") from exc

        response.headers["X-Event-Id"] = event["event_id"]
        return booking

    @app.patch("/bookings/{booking_id}/cancel", response_model=Booking)
    def cancel_booking(booking_id: str, request: Request):
        cancelled, promoted_id = repo(request).cancel_booking(booking_id)
        request.app.state.cache.delete(booking_id)
        if promoted_id is not None:
            request.app.state.cache.delete(promoted_id)
        return cancelled

    @app.patch("/bookings/{booking_id}/attend", response_model=Booking)
    def mark_attended(booking_id: str, request: Request):
        attended = repo(request).mark_attended(booking_id)
        request.app.state.cache.delete(booking_id)
        return attended

    @app.get("/classes/{class_id}/waitlist", response_model=list[Booking])
    def class_waitlist(class_id: str, request: Request):
        return repo(request).waitlist(class_id)

    return app


app = create_app()