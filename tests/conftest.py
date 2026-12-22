"""Configuration pytest pour VoltSense Analytics."""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import app


def pytest_configure(config):  # noqa: D401
    config.addinivalue_line("markers", "slow: marque les tests lents (MILP, clustering).")


@staticmethod  # type: ignore[misc]
def client() -> TestClient:
    """Client de test FastAPI (pas de broker, pas de PostgreSQL requis pour la plupart des tests)."""
    return TestClient(app)
