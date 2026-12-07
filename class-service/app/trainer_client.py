import json
import logging
from datetime import datetime
from urllib.error import HTTPError, URLError

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

TRAINER_SERVICE = "TRAINER-SERVICE"
TIMEOUT_SECONDS = 3
JSON_HEADERS = {"Content-Type": "application/json"}

logger = logging.getLogger(__name__)


class ReservationInfo(BaseModel):

    class_id: str
    trainer_id: str
    starts_at: datetime
    ends_at: datetime


def _detail(exc: HTTPError, default: str) -> str:
    """Komunikat `detail` z odpowiedzi błędu Trainer Service, jeśli da się go odczytać."""
    try:
        body = json.loads(exc.read() or b"{}")
        detail = body.get("detail")
        return detail if isinstance(detail, str) else default
    except Exception:  # brak treści albo nie-JSON - zostaje komunikat domyślny
        return default


async def reserve_trainer(eureka_client, trainer_id: str, class_id: str,
                          starts_at: datetime, ends_at: datetime) -> ReservationInfo:
    """Rezerwuje termin trenera pod zajęcia; przy niepewnym wyniku odwołuje rezerwację (kompensacja)."""
    body = {"class_id": class_id, "starts_at": starts_at.isoformat(), "ends_at": ends_at.isoformat()}
    try:
        response = await eureka_client.do_service(
            TRAINER_SERVICE, f"/trainers/{trainer_id}/reservations",
            return_type="json", method="POST", headers=JSON_HEADERS, data=body, timeout=TIMEOUT_SECONDS,
        )
    except HTTPError as exc:
        if exc.code == 404:
            raise HTTPException(status_code=404, detail="Trainer not found") from exc
        if exc.code == 409:
            raise HTTPException(status_code=409,
                                detail=_detail(exc, "Trainer is not available at this time")) from exc
        raise HTTPException(status_code=502, detail="Trainer Service returned an HTTP error") from exc
    except (URLError, TimeoutError) as exc:
        # Rezerwacja mogła dojść, a odpowiedź nie - odwołujemy ją, żeby termin trenera nie został zajęty.
        await release_trainer_quietly(eureka_client, trainer_id, class_id)
        raise HTTPException(status_code=503, detail="Trainer Service is unavailable") from exc

    try:
        return ReservationInfo.model_validate(response)
    except ValidationError as exc:
        await release_trainer_quietly(eureka_client, trainer_id, class_id)
        raise HTTPException(status_code=502, detail="Trainer Service returned an invalid response") from exc


async def release_trainer(eureka_client, trainer_id: str, class_id: str) -> None:
    """Zwalnia rezerwację terminu (Trainer Service odpowiada 204 także wtedy, gdy rezerwacji już nie ma)."""
    try:
        await eureka_client.do_service(
            TRAINER_SERVICE, f"/trainers/{trainer_id}/reservations/{class_id}",
            return_type="string", method="DELETE", timeout=TIMEOUT_SECONDS,
        )
    except HTTPError as exc:
        raise HTTPException(status_code=502, detail="Trainer Service returned an HTTP error") from exc
    except (URLError, TimeoutError) as exc:
        raise HTTPException(status_code=503, detail="Trainer Service is unavailable") from exc


async def release_trainer_quietly(eureka_client, trainer_id: str, class_id: str) -> None:
    """Kompensacja: próba zwolnienia rezerwacji, której błąd nie przykrywa pierwotnego błędu."""
    try:
        await release_trainer(eureka_client, trainer_id, class_id)
    except HTTPException:
        logger.warning("Compensation failed: reservation %s of trainer %s may still exist", class_id, trainer_id)