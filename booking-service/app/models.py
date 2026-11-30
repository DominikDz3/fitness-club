from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

BookingStatus = Literal["confirmed", "waitlisted", "cancelled", "attended"]


class BookingCreate(BaseModel):
    class_id: str = Field(pattern=r"^C-\d{3,}$")
    membership_id: str = Field(pattern=r"^M-\d{3,}$")


class Booking(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    class_id: str
    membership_id: str
    status: BookingStatus
    created_at: datetime