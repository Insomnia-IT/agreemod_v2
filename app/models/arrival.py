from __future__ import annotations

from datetime import date, datetime, time
from uuid import UUID

from dictionaries import TransportType
from dictionaries.dictionaries import ParticipationRole, ParticipationStatus
from pydantic import ConfigDict

from app.dto.badge import BadgeDTO
from app.dto.direction import DirectionDTO
from app.models.base import DomainModel


class Arrival(DomainModel):
    badge: BadgeDTO | int | UUID
    direction: DirectionDTO | int | UUID | None = None
    role: ParticipationRole | None = None
    arrival_date: date
    arrival_transport: TransportType | None = None
    arrival_registered: time | None = None
    departure_date: date
    departure_transport: TransportType | None = None
    departure_registered: time | None = None
    status: ParticipationStatus
    extra_data: dict | None = None
    comment: str | None = None
    last_updated: datetime | None = None
    deleted: bool | None = False
    nocode_int_id: int | None = None
    #TODO: What should we do with coda index?
    coda_index: str | None = None

    model_config = ConfigDict(
        json_encoders={
            TransportType: lambda t: t.name,
            ParticipationRole: lambda r: r.name,
            ParticipationStatus: lambda s: s.name,
        },
        use_enum_values=False,
    )

    # @field_validator("status", mode="before")
    # @classmethod
    # def convert_status(cls, value: str) -> ParticipationStatus:
    #     try:
    #         return ParticipationStatus[value]
    #     except KeyError:
    #         return value

    # @field_validator("arrival_transport", "departure_transport", mode="before")
    # @classmethod
    # def convert_transport(cls, value: str) -> TransportType:
    #     try:
    #         return TransportType[value]
    #     except KeyError:
    #         return value
