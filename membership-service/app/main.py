import logging
import os
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response

from app import db_models  # noqa: F401  rejestruje tabele w Base.metadata
from app.cache import JsonCache, make_redis
from app.database import Base, make_database
from app.db_models import upgrade_schema
from app.eureka import create_eureka_client
from app.messaging import BrokerUnavailableError, EventHandlerError, RabbitEventBroker
from app.models import Membership, MembershipCreate, SuspendRequest
from app.repository import MembershipConflict, MembershipNotFound, MembershipRepository

SERVICE_NAME = "membership-service"

QUEUE_NAME = "membership.session-events"
ROUTING_KEY = "session.booked"

logger = logging.getLogger(__name__)


def create_app(database_url=None, redis_client=None, eureka_client=None, today=None,
               event_broker=None) -> FastAPI:
    @asynccontextmanager
    async def storage_lifespan(app):
        engine, sessions = make_database(
            database_url or os.getenv("DATABASE_URL", "sqlite:///./app.db")
        )
        client = None
        try:
            client = redis_client if redis_client is not None else make_redis(
                os.getenv("REDIS_URL", "redis://localhost:6379/0")
            )
            Base.metadata.create_all(engine)
            upgrade_schema(engine)
            repository = MembershipRepository(sessions, today=today or date.today)
            repository.seed()
            app.state.engine = engine
            app.state.redis = client
            app.state.repository = repository
            app.state.cache = JsonCache(
                client,
                prefix=os.getenv("CACHE_PREFIX", "lab2:fitness-club:membership-service"),
                ttl=int(os.getenv("CACHE_TTL_SECONDS", "60")),
                resource_name="membership",
            )
            yield
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                engine.dispose()

    eureka = eureka_client if eureka_client is not None else create_eureka_client("MEMBERSHIP-SERVICE", 8101)
    broker = event_broker if event_broker is not None else RabbitEventBroker()

    def bind_queue() -> None:
        broker.bind_queue(QUEUE_NAME, ROUTING_KEY)

    @asynccontextmanager
    async def lifespan(app):
        async with storage_lifespan(app):
            app.state.eureka_client = eureka
            app.state.event_broker = broker
            try:
                bind_queue()
            except BrokerUnavailableError:
                logger.warning("RabbitMQ unavailable at startup; queue %s not bound yet", QUEUE_NAME)
            await eureka.start()
            try:
                yield
            finally:
                try:
                    await eureka.stop()
                finally:
                    broker.close()

    app = FastAPI(title="Membership Service", lifespan=lifespan)

    @app.get("/health")
    def health():
        return {"status": "ok", "service": SERVICE_NAME}

    @app.get("/memberships", response_model=list[Membership])
    def list_memberships(request: Request):
        return request.app.state.repository.list()

    def handle_session_booked(event: dict[str, Any], request: Request) -> None:
        event_id = str(event.get("event_id") or "")
        membership_id = str(event.get("membership_id") or "")
        if not event_id or not membership_id:
            logger.warning("Skipped event without event_id or membership_id: %s", event)
            return
        try:
            applied = request.app.state.repository.apply_session_booked(
                event_id, membership_id, str(event.get("event_type") or "PersonalSessionBooked"))
        except MembershipNotFound:
            logger.warning("Skipped event %s for unknown membership %s", event_id, membership_id)
            return
        if applied:
            request.app.state.cache.delete(membership_id)

    @app.post("/memberships/consume-events")
    def consume_events(request: Request) -> dict[str, Any]:
        try:
            bind_queue()
            consumed = request.app.state.event_broker.consume_available(
                QUEUE_NAME, lambda event: handle_session_booked(event, request))
        except BrokerUnavailableError as exc:
            raise HTTPException(status_code=503, detail="RabbitMQ broker is unavailable") from exc
        except EventHandlerError as exc:
            raise HTTPException(status_code=500,
                                detail="Event processing failed; message returned to the queue") from exc
        return {
            "queue": QUEUE_NAME,
            "consumed_messages": consumed,
            "unique_events_processed": request.app.state.repository.processed_events_count(),
        }

    @app.get("/memberships/{membership_id}", response_model=Membership)
    def get_membership(membership_id: str, request: Request, response: Response):
        cache = request.app.state.cache
        cached, source = cache.get(membership_id)
        if cached is not None:
            response.headers["X-Cache"] = source
            return cached

        try:
            membership = request.app.state.repository.get(membership_id)
        except MembershipNotFound as exc:
            raise HTTPException(status_code=404, detail="Membership not found") from exc

        payload = membership.model_dump(mode="json")
        if source != "BYPASS" and not cache.put(membership_id, payload):
            source = "BYPASS"
        response.headers["X-Cache"] = source
        return payload

    @app.post("/memberships", response_model=Membership, status_code=201)
    def create_membership(payload: MembershipCreate, request: Request):
        try:
            return request.app.state.repository.create(payload)
        except MembershipConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.patch("/memberships/{membership_id}/suspend", response_model=Membership)
    def suspend_membership(membership_id: str, payload: SuspendRequest, request: Request):
        try:
            updated = request.app.state.repository.suspend(membership_id, payload.days)
        except MembershipNotFound as exc:
            raise HTTPException(status_code=404, detail="Membership not found") from exc
        except MembershipConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        request.app.state.cache.delete(membership_id)
        return updated

    @app.patch("/memberships/{membership_id}/resume", response_model=Membership)
    def resume_membership(membership_id: str, request: Request):
        try:
            updated = request.app.state.repository.resume(membership_id)
        except MembershipNotFound as exc:
            raise HTTPException(status_code=404, detail="Membership not found") from exc
        except MembershipConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        request.app.state.cache.delete(membership_id)
        return updated

    return app


app = create_app()