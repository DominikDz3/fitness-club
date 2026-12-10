import logging
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.concurrency import run_in_threadpool

from app import db_models
from app.cache import JsonCache, make_redis
from app.database import Base, make_database
from app.db_models import upgrade_schema
from app.eureka import create_eureka_client
from app.messaging import BrokerUnavailableError, EventHandlerError, RabbitEventBroker
from app.models import GroupClass, GroupClassCreate
from app.repository import ClassRepository, Conflict, NotFound
from app.trainer_client import release_trainer, release_trainer_quietly, reserve_trainer


SERVICE_NAME = "class-service"

QUEUE_NAME = "class.booking-events"
ROUTING_KEY = "booking.created"

logger = logging.getLogger(__name__)


def create_app(database_url=None, redis_client=None, eureka_client=None, event_broker=None) -> FastAPI:
    @asynccontextmanager
    async def storage_lifespan(app):
        engine, sessions = make_database(
            database_url or os.getenv("DATABASE_URL", "sqlite:///./class.db")
        )
        client = None
        try:
            client = redis_client if redis_client is not None else make_redis(
                os.getenv("REDIS_URL", "redis://localhost:6379/0")
            )
            Base.metadata.create_all(engine)
            upgrade_schema(engine)
            repository = ClassRepository(sessions)
            repository.seed()
            app.state.engine = engine
            app.state.redis = client
            app.state.repository = repository
            app.state.cache = JsonCache(
                client,
                prefix=os.getenv("CACHE_PREFIX", "lab2:fitness-club:class-service"),
                ttl=int(os.getenv("CACHE_TTL_SECONDS", "60")),
                resource_name="class",
            )
            yield
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                engine.dispose()

    eureka = eureka_client if eureka_client is not None else create_eureka_client("CLASS-SERVICE", 8103)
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


    app = FastAPI(title="Class Service", lifespan=lifespan)

    @app.exception_handler(NotFound)
    def not_found_handler(request: Request, exc: NotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(Conflict)
    def conflict_handler(request: Request, exc: Conflict):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    def repo(request: Request) -> ClassRepository:
        return request.app.state.repository

    @app.get("/health")
    def health():
        return {"status": "ok", "service": SERVICE_NAME}

    @app.get("/classes", response_model=list[GroupClass])
    def list_classes(request: Request):
        return repo(request).list_classes()

    def handle_booking_created(event: dict[str, Any], request: Request) -> None:
        event_id = str(event.get("event_id") or "")
        class_id = str(event.get("class_id") or "")
        if not event_id or not class_id:
            logger.warning("Skipped event without event_id or class_id: %s", event)
            return
        try:
            applied = repo(request).apply_booking_created(
                event_id, class_id, str(event.get("event_type") or "BookingCreated"))
        except NotFound:
            logger.warning("Skipped event %s for unknown class %s", event_id, class_id)
            return
        if applied:
            request.app.state.cache.delete(class_id)

    @app.post("/classes/consume-events")
    def consume_events(request: Request) -> dict[str, Any]:
        try:
            bind_queue()
            consumed = request.app.state.event_broker.consume_available(
                QUEUE_NAME, lambda event: handle_booking_created(event, request))
        except BrokerUnavailableError as exc:
            raise HTTPException(status_code=503, detail="RabbitMQ broker is unavailable") from exc
        except EventHandlerError as exc:
            raise HTTPException(status_code=500,
                                detail="Event processing failed; message returned to the queue") from exc
        return {
            "queue": QUEUE_NAME,
            "consumed_messages": consumed,
            "unique_events_processed": repo(request).processed_events_count(),
        }

    @app.get("/classes/{class_id}", response_model=GroupClass)
    def get_class(class_id: str, request: Request, response: Response):
        cache = request.app.state.cache
        cached, source = cache.get(class_id)
        if cached is not None:
            response.headers["X-Cache"] = source
            return cached

        payload = repo(request).get_class(class_id).model_dump(mode="json")
        if source != "BYPASS" and not cache.put(class_id, payload):
            source = "BYPASS"
        response.headers["X-Cache"] = source
        return payload

    @app.post("/classes", response_model=GroupClass, status_code=201)
    async def create_class(payload: GroupClassCreate, request: Request):
        # gdy zapis się nie uda, rezerwacja jest odwoływana
        eureka = request.app.state.eureka_client
        class_id = await run_in_threadpool(repo(request).next_class_id)
        await reserve_trainer(eureka, payload.trainer_id, class_id, payload.starts_at, payload.ends_at)
        try:
            return await run_in_threadpool(repo(request).create_class, payload, class_id)
        except Exception:
            await release_trainer_quietly(eureka, payload.trainer_id, class_id)
            raise

    @app.patch("/classes/{class_id}/cancel", response_model=GroupClass)
    async def cancel_class(class_id: str, request: Request):
        # Najpierw zwolnienie terminu trenera; gdy Trainer Service nie odpowiada, zajęcia zostają zaplanowane (503)
        group_class = await run_in_threadpool(repo(request).check_status_change, class_id, "cancelled")
        await release_trainer(request.app.state.eureka_client, group_class.trainer_id, class_id)
        updated = await run_in_threadpool(repo(request).change_status, class_id, "cancelled")
        request.app.state.cache.delete(class_id)
        return updated

    @app.patch("/classes/{class_id}/finish", response_model=GroupClass)
    def finish_class(class_id: str, request: Request):
        updated = repo(request).change_status(class_id, "finished")
        request.app.state.cache.delete(class_id)
        return updated

    return app


app = create_app()