from datetime import datetime
from sqlalchemy import (
    String,
    Integer,
    Boolean,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    CheckConstraint,
    Index,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class UserAccount(Base):
    __tablename__ = "user_accounts"
    __table_args__ = (UniqueConstraint("role", "identifier"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(16), index=True)  # "user" or "depot"
    identifier: Mapped[str] = mapped_column(String(64), index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    security_answer_hash: Mapped[str] = mapped_column(String(256))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Station(Base):
    __tablename__ = "stations"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Route(Base):
    __tablename__ = "routes"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class RouteStop(Base):
    __tablename__ = "route_stops"
    __table_args__ = (UniqueConstraint("route_id", "stop_order"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id", ondelete="CASCADE"), index=True)
    station_id: Mapped[int] = mapped_column(ForeignKey("stations.id"))
    stop_order: Mapped[int] = mapped_column(Integer)
    distance_from_start_km: Mapped[int | None] = mapped_column(Integer, nullable=True)


class SystemParameter(Base):
    __tablename__ = "system_parameters"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class PassengerRequest(Base):
    __tablename__ = "passenger_requests"
    __table_args__ = (
        CheckConstraint("passenger_count > 0"),
        CheckConstraint("source_station_id <> destination_station_id"),
        Index("ix_request_person_od_created", "person_id", "source_station_id", "destination_station_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[str] = mapped_column(String(128), index=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id"), index=True)
    source_station_id: Mapped[int] = mapped_column(ForeignKey("stations.id"))
    destination_station_id: Mapped[int] = mapped_column(ForeignKey("stations.id"))
    passenger_count: Mapped[int] = mapped_column(Integer, default=1)
    travel_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    travel_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="accepted", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ScheduledBus(Base):
    __tablename__ = "scheduled_buses"
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id"), index=True)
    departure_station_id: Mapped[int] = mapped_column(ForeignKey("stations.id"))
    destination_station_id: Mapped[int] = mapped_column(ForeignKey("stations.id"))
    departure_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(24), default="scheduled")


class ScheduledBusSegmentCapacity(Base):
    __tablename__ = "scheduled_bus_segment_capacity"
    __table_args__ = (UniqueConstraint("scheduled_bus_id", "segment_order"), CheckConstraint("available_seats >= 0"))
    id: Mapped[int] = mapped_column(primary_key=True)
    scheduled_bus_id: Mapped[int] = mapped_column(ForeignKey("scheduled_buses.id", ondelete="CASCADE"))
    segment_order: Mapped[int] = mapped_column(Integer)
    available_seats: Mapped[int] = mapped_column(Integer)


class AdditionalBus(Base):
    __tablename__ = "additional_buses"
    id: Mapped[int] = mapped_column(primary_key=True)
    bus_number: Mapped[str] = mapped_column(String(40), unique=True)
    capacity: Mapped[int] = mapped_column(Integer, default=50)
    current_station_id: Mapped[int] = mapped_column(ForeignKey("stations.id"))
    status: Mapped[str] = mapped_column(String(24), default="available", index=True)


class Allocation(Base):
    __tablename__ = "allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id"))
    source_station_id: Mapped[int] = mapped_column(ForeignKey("stations.id"))
    destination_station_id: Mapped[int] = mapped_column(ForeignKey("stations.id"))
    requested_passengers: Mapped[int] = mapped_column(Integer)
    normal_bus_covered: Mapped[int] = mapped_column(Integer, default=0)
    additional_bus_required: Mapped[int] = mapped_column(Integer, default=0)
    additional_bus_assigned: Mapped[int] = mapped_column(Integer, default=0)
    pending_passengers: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AllocationRequest(Base):
    __tablename__ = "allocation_requests"
    __table_args__ = (UniqueConstraint("allocation_id", "request_id"), CheckConstraint("allocated_passengers > 0"))
    id: Mapped[int] = mapped_column(primary_key=True)
    allocation_id: Mapped[int] = mapped_column(ForeignKey("allocations.id", ondelete="CASCADE"), index=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("passenger_requests.id"), index=True)
    allocated_passengers: Mapped[int] = mapped_column(Integer)


class AllocationSegment(Base):
    __tablename__ = "allocation_segments"
    __table_args__ = (UniqueConstraint("allocation_id", "segment_order"), CheckConstraint("passenger_count >= 0"))
    id: Mapped[int] = mapped_column(primary_key=True)
    allocation_id: Mapped[int] = mapped_column(ForeignKey("allocations.id", ondelete="CASCADE"))
    segment_order: Mapped[int] = mapped_column(Integer)
    from_station_id: Mapped[int] = mapped_column(ForeignKey("stations.id"))
    to_station_id: Mapped[int] = mapped_column(ForeignKey("stations.id"))
    passenger_count: Mapped[int] = mapped_column(Integer)


class BusAssignment(Base):
    __tablename__ = "bus_assignments"

    __table_args__ = (
        Index(
            "uq_active_bus_assignment",
            "additional_bus_id",
            unique=True,
            postgresql_where=text("status = 'assigned'"),
            sqlite_where=text("status = 'assigned'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    allocation_id: Mapped[int] = mapped_column(
        ForeignKey("allocations.id"), index=True
    )
    additional_bus_id: Mapped[int] = mapped_column(
        ForeignKey("additional_buses.id"), index=True
    )
    status: Mapped[str] = mapped_column(String(24), default="assigned")
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ServiceHistory(Base):
    __tablename__ = "service_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    allocation_id: Mapped[int] = mapped_column(ForeignKey("allocations.id"), index=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("passenger_requests.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(30))
    passenger_count: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    entity_type: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(80))
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
