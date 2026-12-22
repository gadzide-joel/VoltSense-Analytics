"""Tests d'intégration simulateur + API (sans broker, sans PostgreSQL)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)


class TestSimulatorAPIIntegration:
    @staticmethod
    def _db_available() -> bool:
        """Retourne True si PostgreSQL répond (sinon, les tests DB sont sautés)."""
        resp = client.get("/health")
        return resp.status_code == 200

    def test_device_registration_and_telemetry_flow(self):
        """POST /devices puis POST /devices/{id}/telemetry (compatibilité simulateur)."""
        if not self._db_available():
            pytest.skip("PostgreSQL indisponible : tests DB sautés.")
        reg = client.post(
            "/api/v1/devices",
            json={
                "id": "ESP32_TEST_001",
                "name": "Nœud test",
                "device_type": "meter",
                "location": "Banc d'essai",
                "firmware_version": "1.0.0-sim",
                "status": "active",
            },
        )
        assert reg.status_code in (200, 201, 409), reg.text

        tel = client.post(
            "/api/v1/devices/ESP32_TEST_001/telemetry",
            json={
                "voltage": 229.4,
                "current": 2.1,
                "power": 481.7,
                "frequency": 50.0,
                "temperature": 31.0,
                "soc": None,
                "production_kw": None,
                "status": "ok",
                "is_simulated": True,
            },
        )
        assert tel.status_code in (200, 201), tel.text
        data = tel.json()
        assert data["device_id"] == "ESP32_TEST_001"
        assert data["is_simulated"] is True

    def test_legacy_telemetry_endpoint(self):
        """POST /api/v1/telemetry (endpoint historique conservé pour simulateur.py)."""
        if not self._db_available():
            pytest.skip("PostgreSQL indisponible : tests DB sautés.")
        tel = client.post(
            "/api/v1/telemetry",
            json={
                "device_id": "ESP32_LEGACY",
                "voltage": 230.0,
                "current": 2.0,
                "power": 460.0,
                "frequency": 50.0,
                "temperature": 30.0,
                "status": "ok",
                "is_simulated": True,
            },
        )
        assert tel.status_code in (200, 201), tel.text
