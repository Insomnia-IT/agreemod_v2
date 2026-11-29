from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from dictionaries import TransportType
from dictionaries.dictionaries import ParticipationRole, ParticipationStatus
from pydantic import AliasChoices, BaseModel, Field, field_serializer, field_validator


class Arrival(BaseModel):
    id: UUID
    deleted: bool | None = None
    badge_id: UUID | None = Field(None, validation_alias="badge")
    team_ref: UUID | None = Field(
        None,
        validation_alias=AliasChoices("team", "team_ref"),
    )
    role: ParticipationRole | None = None
    status: ParticipationStatus | None = None
    arrival_date: date | None = None
    arrival_transport: TransportType | None = None
    departure_date: date | None = None
    departure_transport: TransportType | None = None

    @field_validator("status", mode="before")
    @classmethod
    def convert_status(cls, value: str):
        try:
            return ParticipationStatus[value].value
        except KeyError:
            return value

    @field_validator("role", mode="before")
    @classmethod
    def convert_role(cls, value: str):
        if value is None:
            return None
        try:
            return ParticipationRole[value].value
        except KeyError:
            return value

    @field_validator("arrival_transport", "departure_transport", mode="before")
    @classmethod
    def convert_transport(cls, value: str):
        try:
            return TransportType[value].value
        except KeyError:
            return value


class ArrivalWithMetadata(BaseModel):
    actor_badge: UUID | None = None
    date: datetime | None = None
    data: Arrival | None = None


class ArrivalResponse(BaseModel):
    id: UUID
    deleted: bool = False
    badge: UUID | None = None
    team_ref: UUID | None = Field(None, validation_alias="direction")
    role: ParticipationRole | None = None
    status: ParticipationStatus
    arrival_date: date | None = None
    arrival_transport: TransportType | None = None
    departure_date: date | None = None
    departure_transport: TransportType | None = None

    @field_serializer("role", "status", "arrival_transport", "departure_transport")
    def serialize_enums(self, strenum: StrEnum, _info):
        if strenum is None:
            return None
        return strenum.name

    @staticmethod
    def get_strenum_name(strenum: type[StrEnum], value: str):
        return strenum(value).name
