"""
Routeur `/api/v1/devices` : gestion des équipements et ingestion / consultation
de leurs relevés temporels (bruts ou agrégés sur 1m / 15m / 1h via PostgreSQL `date_bin`).
"""
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, literal_column, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])

# Mapping strict vers des littéraux PostgreSQL INTERVAL (aucune interpolation d'entrée utilisateur).
INTERVAL_LITERALS: dict[schemas.AggregationInterval, str] = {
    schemas.AggregationInterval.ONE_MINUTE: "INTERVAL '1 minute'",
    schemas.AggregationInterval.FIFTEEN_MINUTES: "INTERVAL '15 minutes'",
    schemas.AggregationInterval.ONE_HOUR: "INTERVAL '1 hour'",
}

EPOCH_ORIGIN_SQL = "TIMESTAMPTZ '1970-01-01 00:00:00+00'"


def _get_device_or_404(db: Session, device_id: str) -> models.Device:
    device = db.get(models.Device, device_id)
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "device_not_found",
                "message": f"Équipement '{device_id}' introuvable.",
                "details": {"device_id": device_id},
            },
        )
    return device


def _validate_time_range(
    from_ts: Optional[datetime],
    to_ts: Optional[datetime],
) -> tuple[Optional[datetime], Optional[datetime]]:
    start = schemas.normalize_utc(from_ts)
    end = schemas.normalize_utc(to_ts)
    if start is not None and end is not None and start > end:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "invalid_time_range",
                "message": "Le paramètre 'from' doit être antérieur ou égal à 'to'.",
                "details": {"from": start.isoformat(), "to": end.isoformat()},
            },
        )
    return start, end


@router.post(
    "",
    response_model=schemas.DeviceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Enregistrer un nouvel équipement",
    responses=schemas.error_responses(409, 422, 503),
)
def create_device(
    payload: schemas.DeviceCreate,
    db: Session = Depends(get_db),
) -> models.Device:
    if db.get(models.Device, payload.id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "device_already_exists",
                "message": f"L'équipement '{payload.id}' existe déjà.",
                "details": {"device_id": payload.id},
            },
        )

    device = models.Device(
        id=payload.id,
        name=payload.name,
        device_type=payload.device_type.value,
        location=payload.location,
        firmware_version=payload.firmware_version,
        status=payload.status.value,
    )
    db.add(device)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "device_already_exists",
                "message": f"L'équipement '{payload.id}' existe déjà.",
                "details": {"device_id": payload.id},
            },
        )
    db.refresh(device)
    return device


@router.get(
    "",
    response_model=schemas.DeviceListResponse,
    summary="Lister les équipements",
    responses=schemas.error_responses(422, 503),
)
def list_devices(
    device_status: Optional[models.DeviceStatus] = Query(
        default=None,
        alias="status",
        description="Filtrer par état opérationnel.",
    ),
    device_type: Optional[models.DeviceType] = Query(
        default=None,
        description="Filtrer par type d'équipement.",
    ),
    limit: int = Query(default=50, ge=1, le=200, description="Nombre maximal d'équipements."),
    offset: int = Query(default=0, ge=0, description="Décalage de pagination."),
    db: Session = Depends(get_db),
) -> schemas.DeviceListResponse:
    query = db.query(models.Device)
    if device_status is not None:
        query = query.filter(models.Device.status == device_status.value)
    if device_type is not None:
        query = query.filter(models.Device.device_type == device_type.value)

    total = query.count()
    items = (
        query.order_by(models.Device.created_at.desc(), models.Device.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return schemas.DeviceListResponse(total=total, limit=limit, offset=offset, items=items)


@router.get(
    "/{device_id}",
    response_model=schemas.DeviceResponse,
    summary="Consulter un équipement",
    responses=schemas.error_responses(404, 422, 503),
)
def get_device(device_id: str, db: Session = Depends(get_db)) -> models.Device:
    return _get_device_or_404(db, device_id)


@router.post(
    "/{device_id}/telemetry",
    response_model=schemas.TelemetryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingérer un relevé pour un équipement existant",
    responses=schemas.error_responses(404, 422, 503),
)
def create_device_telemetry(
    device_id: str,
    payload: schemas.DeviceTelemetryCreate,
    db: Session = Depends(get_db),
) -> models.Telemetry:
    _get_device_or_404(db, device_id)

    record_kwargs = {
        "device_id": device_id,
        "voltage": payload.voltage,
        "current": payload.current,
        "power": payload.power,
        "frequency": payload.frequency,
        "temperature": payload.temperature,
        "soc": payload.soc,
        "production_kw": payload.production_kw,
        "status": payload.status.value,
        "is_simulated": payload.is_simulated,
    }
    # Ne pas passer timestamp=None explicitement pour laisser PostgreSQL appliquer server_default=func.now().
    if payload.timestamp is not None:
        record_kwargs["timestamp"] = payload.timestamp

    db_telemetry = models.Telemetry(**record_kwargs)
    db.add(db_telemetry)
    db.commit()
    db.refresh(db_telemetry)
    return db_telemetry


def _build_bucket_query(
    device_id: str,
    interval: schemas.AggregationInterval,
    start: Optional[datetime],
    end: Optional[datetime],
):
    t = models.Telemetry
    bucket_start = func.date_bin(
        literal_column(INTERVAL_LITERALS[interval]),
        t.timestamp,
        literal_column(EPOCH_ORIGIN_SQL),
    ).label("bucket_start")

    filters = [t.device_id == device_id]
    if start is not None:
        filters.append(t.timestamp >= start)
    if end is not None:
        filters.append(t.timestamp <= end)

    return (
        select(
            bucket_start,
            func.count(t.id).label("samples"),
            func.avg(t.voltage).label("avg_voltage"),
            func.min(t.voltage).label("min_voltage"),
            func.max(t.voltage).label("max_voltage"),
            func.avg(t.current).label("avg_current"),
            func.avg(t.power).label("avg_power"),
            func.max(t.power).label("max_power"),
            func.avg(t.frequency).label("avg_frequency"),
            func.avg(t.temperature).label("avg_temperature"),
            func.avg(t.soc).label("avg_soc"),
            func.avg(t.production_kw).label("avg_production_kw"),
        )
        .where(*filters)
        .group_by(bucket_start)
    )


@router.get(
    "/{device_id}/telemetry",
    response_model=schemas.DeviceTelemetryListResponse,
    summary="Lire les relevés bruts ou agrégés d'un équipement",
    responses=schemas.error_responses(400, 404, 422, 503),
)
def get_device_telemetry(
    device_id: str,
    from_ts: Optional[datetime] = Query(
        default=None,
        alias="from",
        description="Borne inférieure ISO 8601 (incluse, normalisée en UTC).",
    ),
    to_ts: Optional[datetime] = Query(
        default=None,
        alias="to",
        description="Borne supérieure ISO 8601 (incluse, normalisée en UTC).",
    ),
    interval: Optional[schemas.AggregationInterval] = Query(
        default=None,
        description="Granularité d'agrégation temporelle (`1m`, `15m`, `1h`). Si omise, retourne les relevés bruts.",
    ),
    limit: int = Query(default=100, ge=1, le=5000, description="Nombre maximal de relevés ou de fenêtres."),
    offset: int = Query(default=0, ge=0, description="Décalage de pagination."),
    db: Session = Depends(get_db),
) -> schemas.DeviceTelemetryListResponse:
    _get_device_or_404(db, device_id)
    start, end = _validate_time_range(from_ts, to_ts)

    if interval is None:
        query = db.query(models.Telemetry).filter(models.Telemetry.device_id == device_id)
        if start is not None:
            query = query.filter(models.Telemetry.timestamp >= start)
        if end is not None:
            query = query.filter(models.Telemetry.timestamp <= end)

        total = query.count()
        records = (
            query.order_by(models.Telemetry.timestamp.desc(), models.Telemetry.id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return schemas.DeviceTelemetryListResponse(
            device_id=device_id,
            interval=None,
            total=total,
            limit=limit,
            offset=offset,
            items=records,
        )

    bucket_stmt = _build_bucket_query(device_id, interval, start, end)
    total = db.execute(select(func.count()).select_from(bucket_stmt.subquery())).scalar_one()
    rows = db.execute(
        bucket_stmt.order_by(literal_column("bucket_start DESC")).offset(offset).limit(limit)
    ).mappings().all()

    buckets: List[schemas.TelemetryBucket] = [
        schemas.TelemetryBucket(**dict(row)) for row in rows
    ]
    return schemas.DeviceTelemetryListResponse(
        device_id=device_id,
        interval=interval,
        total=total,
        limit=limit,
        offset=offset,
        items=buckets,
    )
