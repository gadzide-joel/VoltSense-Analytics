"""
Routeur `/api/v1/analytics` : détection statistique d'anomalies (z-score ou IQR)
calculée côté PostgreSQL pour éviter de charger l'historique complet en mémoire.
"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db
from .devices import _get_device_or_404, _validate_time_range

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])

METRIC_COLUMNS = {
    schemas.AnomalyMetric.VOLTAGE: models.Telemetry.voltage,
    schemas.AnomalyMetric.CURRENT: models.Telemetry.current,
    schemas.AnomalyMetric.POWER: models.Telemetry.power,
    schemas.AnomalyMetric.FREQUENCY: models.Telemetry.frequency,
    schemas.AnomalyMetric.TEMPERATURE: models.Telemetry.temperature,
    schemas.AnomalyMetric.SOC: models.Telemetry.soc,
    schemas.AnomalyMetric.PRODUCTION_KW: models.Telemetry.production_kw,
}

DEFAULT_THRESHOLDS = {
    schemas.AnomalyMethod.ZSCORE: 3.0,
    schemas.AnomalyMethod.IQR: 1.5,
}


@router.get(
    "/anomalies",
    response_model=schemas.AnomalyResponse,
    summary="Détecter les anomalies statistiques (z-score ou IQR)",
    responses=schemas.error_responses(400, 404, 422, 503),
)
def detect_anomalies(
    device_id: Optional[str] = Query(
        default=None,
        description="Identifiant d'équipement (si omis, analyse globale multi-équipements).",
    ),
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
    metric: schemas.AnomalyMetric = Query(
        default=schemas.AnomalyMetric.VOLTAGE,
        description="Métrique électrique ou environnementale analysée.",
    ),
    method: schemas.AnomalyMethod = Query(
        default=schemas.AnomalyMethod.ZSCORE,
        description="Méthode statistique (`zscore` ou `iqr`).",
    ),
    threshold: Optional[float] = Query(
        default=None,
        gt=0,
        description="Seuil de sensibilité (défaut : 3.0 pour `zscore`, 1.5 pour `iqr`).",
    ),
    limit: int = Query(
        default=100,
        ge=1,
        le=1000,
        description="Nombre maximal d'anomalies retournées.",
    ),
    db: Session = Depends(get_db),
) -> schemas.AnomalyResponse:
    if device_id is not None:
        _get_device_or_404(db, device_id)

    start, end = _validate_time_range(from_ts, to_ts)
    col = METRIC_COLUMNS[metric]
    applied_threshold = threshold if threshold is not None else DEFAULT_THRESHOLDS[method]

    t = models.Telemetry
    filters = [col.is_not(None)]
    if device_id is not None:
        filters.append(t.device_id == device_id)
    if start is not None:
        filters.append(t.timestamp >= start)
    if end is not None:
        filters.append(t.timestamp <= end)

    if method == schemas.AnomalyMethod.ZSCORE:
        stats_row = db.execute(
            select(
                func.count(col).label("n"),
                func.avg(col).label("mean"),
                func.stddev_samp(col).label("stddev"),
            ).where(*filters)
        ).one()

        sample_size = int(stats_row.n or 0)
        mean = float(stats_row.mean) if stats_row.mean is not None else None
        stddev = float(stats_row.stddev) if stats_row.stddev is not None else None

        if sample_size < 2 or mean is None or stddev is None or stddev == 0.0:
            stats = schemas.AnomalyStats(mean=mean, stddev=stddev) if sample_size > 0 else None
            return schemas.AnomalyResponse(
                method=method,
                metric=metric,
                threshold=applied_threshold,
                device_id=device_id,
                from_ts=start,
                to_ts=end,
                sample_size=sample_size,
                anomaly_count=0,
                stats=stats,
                anomalies=[],
            )

        lower = mean - applied_threshold * stddev
        upper = mean + applied_threshold * stddev
        z_expr = (col - mean) / stddev
        rows = db.execute(
            select(t.id, t.device_id, t.timestamp, col.label("value"), z_expr.label("score"))
            .where(*filters, func.abs(z_expr) >= applied_threshold)
            .order_by(func.abs(z_expr).desc(), t.timestamp.desc())
            .limit(limit)
        ).all()

        anomalies = [
            schemas.AnomalyPoint(
                telemetry_id=row.id,
                device_id=row.device_id,
                timestamp=row.timestamp,
                metric=metric,
                value=float(row.value),
                score=round(float(row.score), 4),
                severity="critical" if abs(float(row.score)) >= applied_threshold * 1.5 else "warning",
            )
            for row in rows
        ]
        stats = schemas.AnomalyStats(
            mean=round(mean, 4),
            stddev=round(stddev, 4),
            lower_bound=round(lower, 4),
            upper_bound=round(upper, 4),
        )
    else:
        stats_row = db.execute(
            select(
                func.count(col).label("n"),
                func.percentile_cont(0.25).within_group(col.asc()).label("q1"),
                func.percentile_cont(0.75).within_group(col.asc()).label("q3"),
            ).where(*filters)
        ).one()

        sample_size = int(stats_row.n or 0)
        q1 = float(stats_row.q1) if stats_row.q1 is not None else None
        q3 = float(stats_row.q3) if stats_row.q3 is not None else None

        if sample_size < 4 or q1 is None or q3 is None:
            stats = schemas.AnomalyStats(q1=q1, q3=q3) if sample_size > 0 else None
            return schemas.AnomalyResponse(
                method=method,
                metric=metric,
                threshold=applied_threshold,
                device_id=device_id,
                from_ts=start,
                to_ts=end,
                sample_size=sample_size,
                anomaly_count=0,
                stats=stats,
                anomalies=[],
            )

        iqr = q3 - q1
        if iqr == 0.0:
            stats = schemas.AnomalyStats(q1=round(q1, 4), q3=round(q3, 4), iqr=0.0)
            return schemas.AnomalyResponse(
                method=method,
                metric=metric,
                threshold=applied_threshold,
                device_id=device_id,
                from_ts=start,
                to_ts=end,
                sample_size=sample_size,
                anomaly_count=0,
                stats=stats,
                anomalies=[],
            )

        lower = q1 - applied_threshold * iqr
        upper = q3 + applied_threshold * iqr
        # Distance au quartile le plus proche normalisée par l'IQR (signée), triée côté PostgreSQL.
        iqr_score = case((col > q3, (col - q3) / iqr), else_=(col - q1) / iqr)
        rows = db.execute(
            select(t.id, t.device_id, t.timestamp, col.label("value"), iqr_score.label("score"))
            .where(*filters, or_(col < lower, col > upper))
            .order_by(func.abs(iqr_score).desc(), t.timestamp.desc())
            .limit(limit)
        ).all()

        anomalies = [
            schemas.AnomalyPoint(
                telemetry_id=row.id,
                device_id=row.device_id,
                timestamp=row.timestamp,
                metric=metric,
                value=float(row.value),
                score=round(float(row.score), 4),
                severity="critical" if abs(float(row.score)) >= 3.0 else "warning",
            )
            for row in rows
        ]
        stats = schemas.AnomalyStats(
            q1=round(q1, 4),
            q3=round(q3, 4),
            iqr=round(iqr, 4),
            lower_bound=round(lower, 4),
            upper_bound=round(upper, 4),
        )

    return schemas.AnomalyResponse(
        method=method,
        metric=metric,
        threshold=applied_threshold,
        device_id=device_id,
        from_ts=start,
        to_ts=end,
        sample_size=sample_size,
        anomaly_count=len(anomalies),
        stats=stats,
        anomalies=anomalies,
    )
