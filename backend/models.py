"""
Modèles SQLAlchemy pour VoltSense Analytics (PostgreSQL).

Choix de schéma et d'indexation :
- `devices.id` est un identifiant naturel texte (max 64 car.) aligné sur
  l'existant `telemetries.device_id` (ex. "Simulateur_PC", "ESP32_SIM_001")
  afin de préserver la rétrocompatibilité des données, du simulateur et du dashboard.
- Les statuts et types sont stockés en VARCHAR + CheckConstraint plutôt qu'en
  ENUM natif PostgreSQL afin de simplifier l'évolution du schéma sans ALTER TYPE.
- L'index composite `ix_telemetries_device_id_timestamp_desc` couvre les filtres
  `device_id = ?` et `timestamp BETWEEN ? AND ? ORDER BY timestamp DESC` via son
  préfixe gauche, ce qui rend redondant un index simple sur `device_id`.
- Les requêtes PostgreSQL documentées (agrégation `date_bin` + détection
  d'anomalies z-score / IQR) ainsi que le script de migration idempotent des
  bases existantes figurent dans `backend/sql/analytics_queries.sql`.
"""
from enum import Enum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from .database import Base


class DeviceType(str, Enum):
    METER = "meter"
    INVERTER = "inverter"
    BATTERY = "battery"
    SIMULATOR = "simulator"
    SENSOR = "sensor"


class DeviceStatus(str, Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    MAINTENANCE = "maintenance"
    FAULT = "fault"


class TelemetryStatus(str, Enum):
    OK = "ok"
    WARNING = "warning"
    FAULT = "fault"
    OFFLINE = "offline"


class Device(Base):
    __tablename__ = "devices"
    __table_args__ = (
        CheckConstraint(
            "device_type IN ('meter', 'inverter', 'battery', 'simulator', 'sensor')",
            name="ck_devices_device_type",
        ),
        CheckConstraint(
            "status IN ('active', 'inactive', 'maintenance', 'fault')",
            name="ck_devices_status",
        ),
    )

    id = Column(String(64), primary_key=True)
    name = Column(String(120), nullable=False)
    device_type = Column(
        String(32),
        nullable=False,
        default=DeviceType.METER.value,
        server_default=DeviceType.METER.value,
    )
    location = Column(String(160), nullable=True)
    firmware_version = Column(String(32), nullable=True)
    status = Column(
        String(20),
        nullable=False,
        default=DeviceStatus.ACTIVE.value,
        server_default=DeviceStatus.ACTIVE.value,
    )
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    telemetries = relationship("Telemetry", back_populates="device", passive_deletes=True)


class Telemetry(Base):
    __tablename__ = "telemetries"
    __table_args__ = (
        Index("ix_telemetries_device_id_timestamp_desc", "device_id", text("timestamp DESC")),
        Index("ix_telemetries_timestamp_desc", text("timestamp DESC")),
        CheckConstraint(
            "soc IS NULL OR (soc >= 0 AND soc <= 100)",
            name="ck_telemetries_soc_range",
        ),
        CheckConstraint(
            "production_kw IS NULL OR production_kw >= 0",
            name="ck_telemetries_production_kw_non_negative",
        ),
        CheckConstraint(
            "status IN ('ok', 'warning', 'fault', 'offline')",
            name="ck_telemetries_status",
        ),
    )

    id = Column(Integer, primary_key=True)
    device_id = Column(
        String(64),
        ForeignKey("devices.id", ondelete="RESTRICT"),
        nullable=False,
    )
    voltage = Column(Float, nullable=True)
    current = Column(Float, nullable=True)
    power = Column(Float, nullable=True)
    frequency = Column(Float, nullable=True)
    temperature = Column(Float, nullable=True, default=30.0)
    soc = Column(Float, nullable=True)
    production_kw = Column(Float, nullable=True)
    status = Column(
        String(20),
        nullable=False,
        default=TelemetryStatus.OK.value,
        server_default=TelemetryStatus.OK.value,
    )
    is_simulated = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    timestamp = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    device = relationship("Device", back_populates="telemetries")
