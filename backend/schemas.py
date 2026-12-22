"""
Schémas Pydantic v2 pour l'API VoltSense Analytics.
Tous les horodatages sont normalisés en UTC afin d'éviter les décalages
entre capteurs, simulateurs et PostgreSQL (TIMESTAMPTZ).
"""
from datetime import datetime, timezone
from enum import Enum
from typing import Any, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import DeviceStatus, DeviceType, TelemetryStatus


class AggregationInterval(str, Enum):
    ONE_MINUTE = "1m"
    FIFTEEN_MINUTES = "15m"
    ONE_HOUR = "1h"


class AnomalyMethod(str, Enum):
    ZSCORE = "zscore"
    IQR = "iqr"


class AnomalyMetric(str, Enum):
    VOLTAGE = "voltage"
    CURRENT = "current"
    POWER = "power"
    FREQUENCY = "frequency"
    TEMPERATURE = "temperature"
    SOC = "soc"
    PRODUCTION_KW = "production_kw"


def normalize_utc(value: Optional[datetime]) -> Optional[datetime]:
    """Convertit un datetime naïf en UTC ou ramène un datetime aware en UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class ErrorResponse(BaseModel):
    """Structure d'erreur JSON retournée par les endpoints de l'API."""

    code: str = Field(..., description="Identifiant machine de l'erreur.")
    message: str = Field(..., description="Message lisible expliquant l'erreur.")
    details: Optional[dict[str, Any]] = Field(
        default=None,
        description="Contexte supplémentaire optionnel (sans données sensibles).",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "code": "not_found",
                "message": "Équipement 'ESP32_999' introuvable.",
                "details": {"device_id": "ESP32_999"},
            }
        }
    )


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {
        "model": ErrorResponse,
        "description": "Requête invalide (ex. plage temporelle `from` > `to`).",
    },
    404: {
        "model": ErrorResponse,
        "description": "Ressource introuvable (ex. `device_id` inexistant).",
    },
    409: {
        "model": ErrorResponse,
        "description": "Conflit (ex. identifiant d'équipement déjà existant).",
    },
    422: {
        "description": "Erreur de validation des paramètres ou du corps JSON (Pydantic).",
    },
    503: {
        "model": ErrorResponse,
        "description": "Base de données PostgreSQL indisponible.",
    },
}


def error_responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    """Sélectionne uniquement les codes d'erreur réellement retournés par un endpoint."""
    return {code: ERROR_RESPONSES[code] for code in status_codes}


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------


class DeviceBase(BaseModel):
    name: str = Field(
        ...,
        min_length=1,
        max_length=120,
        description="Nom lisible de l'équipement.",
    )
    device_type: DeviceType = Field(
        default=DeviceType.METER,
        description="Type d'équipement supervisé.",
    )
    location: Optional[str] = Field(
        default=None,
        max_length=160,
        description="Emplacement physique (ex. 'Tableau principal - Bâtiment A').",
    )
    firmware_version: Optional[str] = Field(
        default=None,
        max_length=32,
        description="Version firmware courante de l'équipement.",
    )
    status: DeviceStatus = Field(
        default=DeviceStatus.ACTIVE,
        description="État opérationnel déclaré de l'équipement.",
    )


class DeviceCreate(DeviceBase):
    id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$",
        description="Identifiant unique naturel de l'équipement (correspond à `telemetries.device_id`).",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "INV_SOLAR_01",
                "name": "Onduleur solaire toiture A",
                "device_type": "inverter",
                "location": "Local technique Nord",
                "firmware_version": "2.4.1",
                "status": "active",
            }
        }
    )


class DeviceResponse(DeviceBase):
    id: str = Field(..., description="Identifiant unique de l'équipement.")
    created_at: datetime = Field(..., description="Date de création en UTC.")

    @field_validator("created_at", mode="after")
    @classmethod
    def coerce_created_at_utc(cls, value: datetime) -> datetime:
        return normalize_utc(value)  # type: ignore[return-value]

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "example": {
                "id": "INV_SOLAR_01",
                "name": "Onduleur solaire toiture A",
                "device_type": "inverter",
                "location": "Local technique Nord",
                "firmware_version": "2.4.1",
                "status": "active",
                "created_at": "2026-12-22T10:15:00Z",
            }
        },
    )


class DeviceListResponse(BaseModel):
    total: int = Field(..., ge=0, description="Nombre total d'équipements correspondant au filtre.")
    limit: int = Field(..., ge=1, description="Taille maximale de la page.")
    offset: int = Field(..., ge=0, description="Décalage appliqué.")
    items: List[DeviceResponse] = Field(..., description="Liste des équipements.")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "total": 1,
                "limit": 50,
                "offset": 0,
                "items": [
                    {
                        "id": "INV_SOLAR_01",
                        "name": "Onduleur solaire toiture A",
                        "device_type": "inverter",
                        "location": "Local technique Nord",
                        "firmware_version": "2.4.1",
                        "status": "active",
                        "created_at": "2026-12-22T10:15:00Z",
                    }
                ],
            }
        }
    )


# ---------------------------------------------------------------------------
# Telemetry
# ---------------------------------------------------------------------------


class TelemetryFields(BaseModel):
    voltage: float = Field(..., ge=0, le=1000, description="Tension mesurée en volts (V).")
    current: float = Field(..., ge=0, le=500, description="Courant mesuré en ampères (A).")
    power: float = Field(..., ge=0, description="Puissance active en watts (W).")
    frequency: float = Field(..., gt=0, le=100, description="Fréquence réseau en hertz (Hz).")
    temperature: Optional[float] = Field(
        default=30.0,
        ge=-50,
        le=150,
        description="Température mesurée en degrés Celsius (°C).",
    )
    soc: Optional[float] = Field(
        default=None,
        ge=0,
        le=100,
        description="État de charge batterie (State of Charge) en % (optionnel).",
    )
    production_kw: Optional[float] = Field(
        default=None,
        ge=0,
        description="Production locale instantanée en kilowatts (kW, optionnel).",
    )
    status: TelemetryStatus = Field(
        default=TelemetryStatus.OK,
        description="État de qualité du relevé.",
    )
    is_simulated: bool = Field(
        default=False,
        description="Indique si la mesure provient d'un simulateur.",
    )
    timestamp: Optional[datetime] = Field(
        default=None,
        description="Horodatage ISO 8601 (normalisé en UTC). Si absent, heure serveur UTC.",
    )

    @field_validator("timestamp", mode="after")
    @classmethod
    def coerce_timestamp_utc(cls, value: Optional[datetime]) -> Optional[datetime]:
        return normalize_utc(value)


class TelemetryCreate(TelemetryFields):
    """Payload rétrocompatible pour `POST /api/v1/telemetry`."""

    device_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Identifiant de l'équipement émetteur.",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "Simulateur_PC",
                "voltage": 229.4,
                "current": 2.35,
                "power": 539.09,
                "frequency": 50.0,
                "temperature": 31.2,
                "soc": None,
                "production_kw": 0.85,
                "status": "ok",
                "is_simulated": True,
            }
        }
    )


class DeviceTelemetryCreate(TelemetryFields):
    """Payload strict pour `POST /api/v1/devices/{device_id}/telemetry`."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "voltage": 230.1,
                "current": 3.1,
                "power": 713.31,
                "frequency": 50.02,
                "temperature": 32.5,
                "soc": 78.4,
                "production_kw": 1.62,
                "status": "ok",
                "is_simulated": False,
                "timestamp": "2026-12-22T12:00:00+01:00",
            }
        }
    )


class TelemetryResponse(BaseModel):
    """
    Représentation retournée d'une mesure. Les grandeurs numériques sont
    optionnelles pour tolérer d'éventuels NULL sur des lignes historiques.
    """

    id: int = Field(..., description="Identifiant interne auto-incrémenté.")
    device_id: str = Field(..., description="Identifiant de l'équipement.")
    voltage: Optional[float] = Field(default=None, description="Tension (V).")
    current: Optional[float] = Field(default=None, description="Courant (A).")
    power: Optional[float] = Field(default=None, description="Puissance active (W).")
    frequency: Optional[float] = Field(default=None, description="Fréquence (Hz).")
    temperature: Optional[float] = Field(default=None, description="Température (°C).")
    soc: Optional[float] = Field(default=None, description="État de charge batterie (%).")
    production_kw: Optional[float] = Field(default=None, description="Production locale (kW).")
    status: TelemetryStatus = Field(default=TelemetryStatus.OK, description="Statut du relevé.")
    is_simulated: bool = Field(default=False, description="Mesure issue d'un simulateur.")
    timestamp: datetime = Field(..., description="Horodatage UTC du relevé.")

    @field_validator("timestamp", mode="after")
    @classmethod
    def coerce_timestamp_utc(cls, value: datetime) -> datetime:
        return normalize_utc(value)  # type: ignore[return-value]

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "example": {
                "id": 142,
                "device_id": "INV_SOLAR_01",
                "voltage": 230.1,
                "current": 3.1,
                "power": 713.31,
                "frequency": 50.02,
                "temperature": 32.5,
                "soc": 78.4,
                "production_kw": 1.62,
                "status": "ok",
                "is_simulated": False,
                "timestamp": "2026-12-22T11:00:00Z",
            }
        },
    )


class TelemetryBucket(BaseModel):
    """Agrégat temporel sur une fenêtre `1m`, `15m` ou `1h` (PostgreSQL `date_bin`)."""

    bucket_start: datetime = Field(..., description="Début de la fenêtre temporelle en UTC.")
    samples: int = Field(..., ge=1, description="Nombre de relevés dans la fenêtre.")
    avg_voltage: Optional[float] = Field(default=None, description="Tension moyenne (V).")
    min_voltage: Optional[float] = Field(default=None, description="Tension minimale (V).")
    max_voltage: Optional[float] = Field(default=None, description="Tension maximale (V).")
    avg_current: Optional[float] = Field(default=None, description="Courant moyen (A).")
    avg_power: Optional[float] = Field(default=None, description="Puissance moyenne (W).")
    max_power: Optional[float] = Field(default=None, description="Puissance maximale (W).")
    avg_frequency: Optional[float] = Field(default=None, description="Fréquence moyenne (Hz).")
    avg_temperature: Optional[float] = Field(default=None, description="Température moyenne (°C).")
    avg_soc: Optional[float] = Field(default=None, description="SOC moyen (%).")
    avg_production_kw: Optional[float] = Field(
        default=None,
        description="Production locale moyenne (kW).",
    )

    @field_validator("bucket_start", mode="after")
    @classmethod
    def coerce_bucket_utc(cls, value: datetime) -> datetime:
        return normalize_utc(value)  # type: ignore[return-value]

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "bucket_start": "2026-12-22T11:00:00Z",
                "samples": 12,
                "avg_voltage": 229.8,
                "min_voltage": 225.4,
                "max_voltage": 234.1,
                "avg_current": 2.9,
                "avg_power": 666.4,
                "max_power": 820.0,
                "avg_frequency": 50.0,
                "avg_temperature": 31.8,
                "avg_soc": 76.2,
                "avg_production_kw": 1.45,
            }
        }
    )


class DeviceTelemetryListResponse(BaseModel):
    """Réponse paginée des relevés bruts ou agrégés d'un équipement."""

    device_id: str = Field(..., description="Identifiant de l'équipement interrogé.")
    interval: Optional[AggregationInterval] = Field(
        default=None,
        description="Granularité d'agrégation appliquée, ou null pour les données brutes.",
    )
    total: int = Field(..., ge=0, description="Nombre total de relevés ou de fenêtres.")
    limit: int = Field(..., ge=1, description="Taille maximale de la page.")
    offset: int = Field(..., ge=0, description="Décalage appliqué.")
    items: List[Union[TelemetryResponse, TelemetryBucket]] = Field(
        ...,
        description="Relevés bruts (`interval=null`) ou agrégats temporels (`1m`/`15m`/`1h`).",
    )


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------


class AnomalyStats(BaseModel):
    mean: Optional[float] = Field(default=None, description="Moyenne de l'échantillon (z-score).")
    stddev: Optional[float] = Field(
        default=None,
        description="Écart-type échantillonnal STDDEV_SAMP (z-score).",
    )
    q1: Optional[float] = Field(default=None, description="Premier quartile (IQR).")
    q3: Optional[float] = Field(default=None, description="Troisième quartile (IQR).")
    iqr: Optional[float] = Field(default=None, description="Écart interquartile Q3 - Q1 (IQR).")
    lower_bound: Optional[float] = Field(default=None, description="Seuil bas de normalité.")
    upper_bound: Optional[float] = Field(default=None, description="Seuil haut de normalité.")


class AnomalyPoint(BaseModel):
    telemetry_id: int = Field(..., description="Identifiant du relevé en anomalie.")
    device_id: str = Field(..., description="Identifiant de l'équipement.")
    timestamp: datetime = Field(..., description="Horodatage UTC du relevé.")
    metric: AnomalyMetric = Field(..., description="Métrique analysée.")
    value: float = Field(..., description="Valeur observée.")
    score: float = Field(
        ...,
        description="Score d'anomalie : z-score signé ou distance normalisée en multiples d'IQR.",
    )
    severity: Literal["warning", "critical"] = Field(
        ...,
        description="Niveau de sévérité (critical si |z| >= 1.5*seuil ou distance IQR >= 3.0).",
    )

    @field_validator("timestamp", mode="after")
    @classmethod
    def coerce_timestamp_utc(cls, value: datetime) -> datetime:
        return normalize_utc(value)  # type: ignore[return-value]


class AnomalyResponse(BaseModel):
    method: AnomalyMethod = Field(..., description="Méthode statistique utilisée (`zscore` ou `iqr`).")
    metric: AnomalyMetric = Field(..., description="Grandeur électrique ou environnementale analysée.")
    threshold: float = Field(..., gt=0, description="Seuil appliqué (3.0 par défaut en z-score, 1.5 en IQR).")
    device_id: Optional[str] = Field(default=None, description="Filtre équipement éventuel.")
    from_ts: Optional[datetime] = Field(
        default=None,
        alias="from",
        description="Borne inférieure UTC (incluse).",
    )
    to_ts: Optional[datetime] = Field(
        default=None,
        alias="to",
        description="Borne supérieure UTC (incluse).",
    )
    sample_size: int = Field(..., ge=0, description="Nombre d'observations non NULL évaluées.")
    anomaly_count: int = Field(..., ge=0, description="Nombre d'anomalies retournées.")
    stats: Optional[AnomalyStats] = Field(
        default=None,
        description="Statistiques descriptives calculées sur l'échantillon.",
    )
    anomalies: List[AnomalyPoint] = Field(..., description="Points détectés hors seuil.")

    model_config = ConfigDict(
        populate_by_name=True,
        json_schema_extra={
            "example": {
                "method": "zscore",
                "metric": "voltage",
                "threshold": 3.0,
                "device_id": "INV_SOLAR_01",
                "from": "2026-12-21T00:00:00Z",
                "to": "2026-12-22T23:59:59Z",
                "sample_size": 1240,
                "anomaly_count": 1,
                "stats": {
                    "mean": 229.9,
                    "stddev": 3.2,
                    "q1": None,
                    "q3": None,
                    "iqr": None,
                    "lower_bound": 220.3,
                    "upper_bound": 239.5,
                },
                "anomalies": [
                    {
                        "telemetry_id": 815,
                        "device_id": "INV_SOLAR_01",
                        "timestamp": "2026-12-22T09:14:22Z",
                        "metric": "voltage",
                        "value": 244.8,
                        "score": 4.66,
                        "severity": "critical",
                    }
                ],
            }
        },
    )
