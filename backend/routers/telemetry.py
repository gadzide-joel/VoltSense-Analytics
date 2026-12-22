"""
Routeur de compatibilité `/api/v1/telemetry` utilisé par `simulateur.py` et `dashboard.html`.
Les nouveaux clients devraient privilégier `/api/v1/devices/{device_id}/telemetry`.
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"])


def _ensure_device_exists(db: Session, device_id: str) -> None:
    """Crée automatiquement l'équipement s'il est absent (compatibilité simulateur hérité)."""
    if db.get(models.Device, device_id) is not None:
        return
    try:
        with db.begin_nested():
            db.add(
                models.Device(
                    id=device_id,
                    name=device_id,
                    device_type=models.DeviceType.METER.value,
                    status=models.DeviceStatus.ACTIVE.value,
                )
            )
            db.flush()
    except IntegrityError:
        # Insertion concurrente déjà effectuée par une autre requête.
        pass


@router.post(
    "",
    response_model=schemas.TelemetryResponse,
    summary="Ingérer un relevé (endpoint historique rétrocompatible)",
    responses=schemas.error_responses(422, 503),
)
def create_telemetry(
    telemetry: schemas.TelemetryCreate,
    db: Session = Depends(get_db),
) -> models.Telemetry:
    _ensure_device_exists(db, telemetry.device_id)

    record_kwargs = {
        "device_id": telemetry.device_id,
        "voltage": telemetry.voltage,
        "current": telemetry.current,
        "power": telemetry.power,
        "frequency": telemetry.frequency,
        "temperature": telemetry.temperature,
        "soc": telemetry.soc,
        "production_kw": telemetry.production_kw,
        "status": telemetry.status.value,
        "is_simulated": telemetry.is_simulated,
    }
    if telemetry.timestamp is not None:
        record_kwargs["timestamp"] = telemetry.timestamp

    db_telemetry = models.Telemetry(**record_kwargs)
    db.add(db_telemetry)
    db.commit()
    db.refresh(db_telemetry)
    return db_telemetry


@router.get(
    "",
    response_model=List[schemas.TelemetryResponse],
    summary="Lire les derniers relevés (endpoint historique rétrocompatible)",
    responses=schemas.error_responses(422, 503),
)
def get_telemetries(
    limit: int = Query(default=20, ge=1, le=1000, description="Nombre maximal de relevés retournés."),
    device_id: Optional[str] = Query(default=None, description="Filtre optionnel par équipement."),
    db: Session = Depends(get_db),
) -> List[models.Telemetry]:
    query = db.query(models.Telemetry)
    if device_id is not None:
        query = query.filter(models.Telemetry.device_id == device_id)
    return query.order_by(models.Telemetry.id.desc()).limit(limit).all()
