from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict

class RequestCreate(BaseModel):
    route_id: int
    source_station_id: int
    destination_station_id: int
    passenger_count: int = Field(default=1, ge=1)

class RequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    person_id: str
    route_id: int
    source_station_id: int
    destination_station_id: int
    passenger_count: int
    status: str
    created_at: datetime

class EvaluationIn(BaseModel):
    route_id: int | None = None

class AssignmentIn(BaseModel):
    additional_bus_id: int
