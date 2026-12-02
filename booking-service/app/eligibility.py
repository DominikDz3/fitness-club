from datetime import date, datetime, time
from urllib.error import HTTPError, URLError

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

from app.models import BookingCreate

CLASS_SERVICE = "CLASS-SERVICE"
MEMBERSHIP_SERVICE = "MEMBERSHIP-SERVICE"
TIMEOUT_SECONDS = 3
MORNING_UNTIL = time(12, 0)


class ClassInfo(BaseModel):
    """Tylko te pola odpowiedzi Class Service, których potrzebuje Booking Service."""

    id: str
    starts_at: datetime
    capacity: int
    status: str


class MembershipInfo(BaseModel):
    """Tylko te pola odpowiedzi Membership Service, których potrzebuje Booking Service."""

    id: str
    type: str
    status: str
    valid_from: date
    valid_to: date


async def _fetch(eureka_client, app_name: str, path: str, label: str, model):
    try:
        body = await eureka_client.do_service(app_name, path, return_type="json", timeout=TIMEOUT_SECONDS)
    except HTTPError as exc:
        if exc.code == 404:
            raise HTTPException(status_code=404, detail=f"{label} not found") from exc
        raise HTTPException(status_code=502, detail=f"{label} Service returned an HTTP error") from exc
    except (URLError, TimeoutError) as exc:
        raise HTTPException(status_code=503, detail=f"{label} Service is unavailable") from exc

    try:
        return model.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(status_code=502, detail=f"{label} Service returned an invalid response") from exc


async def check_booking_allowed(eureka_client, payload: BookingCreate) -> ClassInfo:
    """Sprawdza zajęcia w Class Service i karnet w Membership Service; zwraca zajęcia (z limitem miejsc)."""
    group_class = await _fetch(eureka_client, CLASS_SERVICE, f"/classes/{payload.class_id}", "Class", ClassInfo)
    if group_class.status != "scheduled":
        raise HTTPException(status_code=409,
                            detail=f"Class is not open for booking (status '{group_class.status}')")

    membership = await _fetch(eureka_client, MEMBERSHIP_SERVICE, f"/memberships/{payload.membership_id}",
                              "Membership", MembershipInfo)
    if membership.status != "active":
        raise HTTPException(status_code=409, detail=f"Membership is not active (status '{membership.status}')")
    if membership.type == "gym_only":
        raise HTTPException(status_code=409, detail="Membership type 'gym_only' does not include group classes")
    if not membership.valid_from <= group_class.starts_at.date() <= membership.valid_to:
        raise HTTPException(status_code=409, detail="Membership is not valid on the class date")
    if membership.type == "morning" and group_class.starts_at.time() >= MORNING_UNTIL:
        raise HTTPException(status_code=409,
                            detail="Membership type 'morning' allows only classes starting before 12:00")
    return group_class