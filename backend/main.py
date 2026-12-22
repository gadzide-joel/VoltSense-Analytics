"""Point d'entrée de l'API FastAPI VoltSense Analytics."""
from contextlib import asynccontextmanager
import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import models, schemas
from .database import engine
from .routers import analytics, devices, optimization, telemetry

logger = logging.getLogger(__name__)

OPENAPI_TAGS = [
    {
        "name": "devices",
        "description": "Gestion des équipements et séries temporelles brutes ou agrégées.",
    },
    {
        "name": "telemetry",
        "description": "Endpoints historiques `/api/v1/telemetry` conservés pour le simulateur et le dashboard.",
    },
    {
        "name": "analytics",
        "description": "Détection statistique d'anomalies (z-score et IQR) côté PostgreSQL.",
    },
    {
        "name": "optimization",
        "description": "Dispatch MILP du mini-réseau hybride (générateur, batterie, solaire).",
    },
    {
        "name": "system",
        "description": "Endpoints de base et vérification de disponibilité.",
    },
]


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Initialise les tables manquantes au démarrage (sans effet à l'import du module)."""
    try:
        models.Base.metadata.create_all(bind=engine)
    except SQLAlchemyError as exc:
        logger.warning(
            "PostgreSQL indisponible au démarrage ; create_all reporté (%s).",
            exc.__class__.__name__,
        )
    yield


app = FastAPI(
    title="VoltSense Analytics API",
    description=(
        "API IoT de supervision de qualité électrique et de santé machine.\n\n"
        "- Horodatages normalisés en UTC (`TIMESTAMPTZ`).\n"
        "- Agrégations temporelles `1m`, `15m`, `1h` via PostgreSQL `date_bin`.\n"
        "- Détection statistique d'anomalies via `z-score` ou `IQR`.\n"
        "- Dispatch MILP du mini-réseau hybride via `/api/v1/optimization/dispatch`.\n"
        "- Endpoints historiques `/api/v1/telemetry` maintenus pour rétrocompatibilité."
    ),
    version="2.0.0",
    openapi_tags=OPENAPI_TAGS,
    lifespan=lifespan,
)

# CORS ouvert conservé pour dashboard.html (sera durci lors d'une étape dédiée).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(HTTPException)
async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
    if isinstance(exc.detail, dict) and {"code", "message"}.issubset(exc.detail.keys()):
        payload: dict[str, Any] = exc.detail
    else:
        payload = {
            "code": f"http_{exc.status_code}",
            "message": str(exc.detail),
            "details": None,
        }
    return JSONResponse(status_code=exc.status_code, content=payload)


@app.exception_handler(SQLAlchemyError)
async def sqlalchemy_exception_handler(_: Request, exc: SQLAlchemyError) -> JSONResponse:
    logger.error("Erreur base de données : %s", exc.__class__.__name__)
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=schemas.ErrorResponse(
            code="database_unavailable",
            message="La base de données PostgreSQL est temporairement indisponible.",
            details=None,
        ).model_dump(),
    )


app.include_router(devices.router)
app.include_router(telemetry.router)
app.include_router(analytics.router)
app.include_router(optimization.router)


@app.get("/", tags=["system"], summary="Message d'accueil")
def read_root():
    return {"message": "Bienvenue sur l'API VoltSense Analytics"}


@app.get(
    "/health",
    tags=["system"],
    summary="Vérifier l'état de l'API et de PostgreSQL",
    responses={503: schemas.ERROR_RESPONSES[503]},
)
def health_check():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "database": "reachable"}
