from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class RequestCreate(BaseModel):
    route_id: int
    source_station_id: int
    destination_station_id: int
    passenger_count: int = Field(default=1, ge=1)
    travel_date: str | None = Field(default=None, max_length=10)
    travel_time: str | None = Field(default=None, max_length=5)


class RequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    person_id: str
    route_id: int
    source_station_id: int
    destination_station_id: int
    passenger_count: int
    travel_date: str | None = None
    travel_time: str | None = None
    status: str
    created_at: datetime


class EvaluationIn(BaseModel):
    route_id: int | None = None


class AssignmentIn(BaseModel):
    additional_bus_id: int


class SignupIn(BaseModel):
    role: str = Field(pattern="^(user|depot)$")
    identifier: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    security_answer: str = Field(min_length=1, max_length=128)


class LoginIn(BaseModel):
    role: str = Field(pattern="^(user|depot)$")
    identifier: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ForgotPasswordIn(BaseModel):
    role: str = Field(pattern="^(user|depot)$")
    identifier: str = Field(min_length=3, max_length=64)
    security_answer: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class AuthOut(BaseModel):
    role: str
    identifier: str
    message: str
