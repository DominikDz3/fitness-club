import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app import db_models  # noqa: F401  rejestruje tabele w Base.metadata
from app.cache import JsonCache, make_redis
from app.database import Base, make_database
from app.eureka import create_eureka_client
from app.membership_client import ensure_membership_allows_session
from app.messaging import BrokerUnavailableError, RabbitEventBroker
from app.models import (
    Availability, AvailabilityCreate, Reservation, ReservationCreate, ScheduleEntry, Session,
    SessionCreate, Trainer, TrainerCreate, TrainerStatusUpdate,
)
from app.repository import Conflict, NotFound, TrainerRepository

SERVICE_NAME = "trainer-service"

ROUTING_KEY = "session.booked"
EVENT_TYPE = "PersonalSessionBooked"


def session_booked_event(session: Session) -> dict:
    return {
        "event_id": f"evt-{uuid.uuid4().hex[:12]}",
        "event_type": EVENT_TYPE,
        "session_id": session.id,
        "trainer_id": session.trainer_id,
        "membership_id": session.membership_id,
        "starts_at": session.starts_at.isoformat(),
        "ends_at": session.ends_at.isoformat(),
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }


def create_app(database_url=None, redis_client=None, eureka_client=None, event_broker=None) -> FastAPI:
    @asynccontextmanager
    async def storage_lifespan(app):
        engine, sessions = make_database(
            database_url or os.getenv("DATABASE_URL", "sqlite:///./trainer.db")
        )
        client = None
        try:
            client = redis_client if redis_client is not None else make_redis(
                os.getenv("REDIS_URL", "redis://localhost:6379/0")
            )
            Base.metadata.create_all(engine)
            repository = TrainerRepository(sessions)
            repository.seed()
            app.state.engine = engine
            app.state.redis = client
            app.state.repository = repository
            app.state.cache = JsonCache(
                client,
                prefix=os.getenv("CACHE_PREFIX", "lab2:fitness-club:trainer-service"),
                ttl=int(os.getenv("CACHE_TTL_SECONDS", "60")),
                resource_name="trainer",
            )
            yield
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                engine.dispose()

    eureka = eureka_client if eureka_client is not None else create_eureka_client("TRAINER-SERVICE", 8102)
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

    app = FastAPI(title="Trainer Service", lifespan=lifespan)

    @app.exception_handler(NotFound)
    def not_found_handler(request: Request, exc: NotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(Conflict)
    def conflict_handler(request: Request, exc: Conflict):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    def repo(request: Request) -> TrainerRepository:
        return request.app.state.repository

    @app.get("/health")
    def health():
        return {"status": "ok", "service": SERVICE_NAME}


    @app.get("/trainers", response_model=list[Trainer])
    def list_trainers(request: Request):
        return repo(request).list_trainers()

    @app.get("/trainers/{trainer_id}", response_model=Trainer)
    def get_trainer(trainer_id: str, request: Request, response: Response):
        cache = request.app.state.cache
        cached, source = cache.get(trainer_id)
        if cached is not None:
            response.headers["X-Cache"] = source
            return cached

        payload = repo(request).get_trainer(trainer_id).model_dump(mode="json")
        if source != "BYPASS" and not cache.put(trainer_id, payload):
            source = "BYPASS"
        response.headers["X-Cache"] = source
        return payload

    @app.post("/trainers", response_model=Trainer, status_code=201)
    def create_trainer(payload: TrainerCreate, request: Request):
        return repo(request).create_trainer(payload)

    @app.patch("/trainers/{trainer_id}/status", response_model=Trainer)
    def set_trainer_status(trainer_id: str, payload: TrainerStatusUpdate, request: Request):
        updated = repo(request).set_trainer_status(trainer_id, payload.status)
        request.app.state.cache.delete(trainer_id)
        return updated

    @app.get("/trainers/{trainer_id}/availability", response_model=list[Availability])
    def list_availability(trainer_id: str, request: Request):
        return repo(request).list_availability(trainer_id)

    @app.post("/trainers/{trainer_id}/availability", response_model=Availability, status_code=201)
    def add_availability(trainer_id: str, payload: AvailabilityCreate, request: Request):
        return repo(request).add_availability(trainer_id, payload)

    @app.post("/trainers/{trainer_id}/reservations", response_model=Reservation, status_code=201)
    def reserve_for_class(trainer_id: str, payload: ReservationCreate, request: Request, response: Response):
        reservation, created = repo(request).reserve_for_class(trainer_id, payload)
        if not created:
            response.status_code = 200
        return reservation

    @app.delete("/trainers/{trainer_id}/reservations/{class_id}", status_code=204)
    def release_reservation(trainer_id: str, class_id: str, request: Request):
        # odwołanie zajęć albo kompensacja po nieudanym zapisie w Class Service
        repo(request).release_reservation(trainer_id, class_id)
        return Response(status_code=204)

    @app.get("/trainers/{trainer_id}/schedule", response_model=list[ScheduleEntry])
    def trainer_schedule(trainer_id: str, request: Request):
        return repo(request).schedule(trainer_id)

    @app.get("/sessions", response_model=list[Session])
    def list_sessions(request: Request):
        return repo(request).list_sessions()

    @app.get("/sessions/{session_id}", response_model=Session)
    def get_session(session_id: str, request: Request):
        return repo(request).get_session(session_id)

    @app.post("/sessions", response_model=Session, status_code=201)
    async def create_session(payload: SessionCreate, request: Request, response: Response):
        await ensure_membership_allows_session(request.app.state.eureka_client, payload)
        session = await run_in_threadpool(repo(request).create_session, payload)

        event = session_booked_event(session)
        try:
            await run_in_threadpool(request.app.state.event_broker.publish, ROUTING_KEY, event)
        except BrokerUnavailableError as exc:
            # publikacja jest warunkiem przyjęcia żądania: bez zdarzenia sesja nie zostaje (kompensacja)
            await run_in_threadpool(repo(request).delete_session, session.id)
            raise HTTPException(status_code=503, detail="RabbitMQ broker is unavailable") from exc

        response.headers["X-Event-Id"] = event["event_id"]
        return session

    @app.patch("/sessions/{session_id}/cancel", response_model=Session)
    def cancel_session(session_id: str, request: Request):
        return repo(request).cancel_session(session_id)

    return app


app = create_app()