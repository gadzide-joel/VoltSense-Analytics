"""Tests de l'API FastAPI (OpenAPI, validation 422, santé, dispatch MILP)."""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)


class TestOpenAPI:
    def test_openapi_schema_generated(self):
        resp = client.get("/openapi.json")
        assert resp.status_code == 200
        schema = resp.json()
        assert schema["openapi"].startswith("3.")
        assert "info" in schema
        assert "paths" in schema

    def test_dispatch_endpoint_in_openapi(self):
        schema = client.get("/openapi.json").json()
        paths = schema["paths"]
        assert "/api/v1/optimization/dispatch" in paths
        post_op = paths["/api/v1/optimization/dispatch"]["post"]
        assert post_op is not None
        assert "200" in post_op.get("responses", {})
        assert "422" in post_op.get("responses", {})

    def test_health_endpoint_structure(self):
        # Peut échouer si PostgreSQL indisponible ; on vérifie juste que la route répond.
        resp = client.get("/health")
        assert resp.status_code in (200, 503)


class TestDispatchAPI:
    def test_dispatch_basic(self):
        payload = {
            "n_time_steps": 24,
            "dt_hours": 0.5,
            "load_priority_kw": [10.0] * 24,
            "load_non_priority_kw": [5.0] * 24,
            "solar_pv_kw": [0.0] * 24,
            "gen_pmin_kw": 0.0,
            "gen_pmax_kw": 50.0,
            "gen_cost_per_kwh": 0.30,
            "batt_capacity_kwh": 10.0,
            "batt_soc_min_kwh": 1.0,
            "batt_soc_max_kwh": 9.0,
            "batt_soc_initial_kwh": 5.0,
            "batt_p_charge_max_kw": 5.0,
            "batt_p_discharge_max_kw": 5.0,
            "shedding_penalty_per_kwh": 5.0,
        }
        resp = client.post("/api/v1/optimization/dispatch", json=payload)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["feasible"] is True
        assert data["status"] == "Optimal"
        assert data["cost_total"] >= 0
        assert data["naive_cost_total"] >= 0
        assert len(data["soc"]) == 24
        assert len(data["schedules"]["Pg"]) == 24
        assert data["gain_pourcent"] is not None or data["naive_cost_total"] == 0

    def test_dispatch_default_profiles_padding(self):
        """Les profils plus courts que n_time_steps sont paddingés à 0."""
        payload = {
            "n_time_steps": 8,
            "dt_hours": 0.25,
            "load_priority_kw": [1.0, 2.0],
            "load_non_priority_kw": [0.5],
            "solar_pv_kw": [],
            "gen_pmax_kw": 20.0,
        }
        resp = client.post("/api/v1/optimization/dispatch", json=payload)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["feasible"] is True

    def test_dispatch_422_on_invalid_soc_bounds(self):
        """batt_soc_max <= batt_soc_min doit être rejeté (422)."""
        payload = {
            "n_time_steps": 4,
            "dt_hours": 1.0,
            "load_priority_kw": [1.0] * 4,
            "load_non_priority_kw": [0.0] * 4,
            "solar_pv_kw": [0.0] * 4,
            "gen_pmax_kw": 20.0,
            "batt_soc_min_kwh": 10.0,
            "batt_soc_max_kwh": 5.0,  # invalide : <= min
        }
        resp = client.post("/api/v1/optimization/dispatch", json=payload)
        assert resp.status_code == 422, resp.text

    def test_dispatch_422_on_negative_gen_pmax(self):
        payload = {
            "n_time_steps": 4,
            "dt_hours": 1.0,
            "load_priority_kw": [1.0] * 4,
            "load_non_priority_kw": [0.0] * 4,
            "solar_pv_kw": [0.0] * 4,
            "gen_pmax_kw": -5.0,  # invalide
        }
        resp = client.post("/api/v1/optimization/dispatch", json=payload)
        assert resp.status_code == 422, resp.text

    def test_dispatch_milp_le_naive_via_api(self):
        payload = {
            "n_time_steps": 32,
            "dt_hours": 0.5,
            "load_priority_kw": [10.0] * 32,
            "load_non_priority_kw": [5.0] * 32,
            "solar_pv_kw": [0.0] * 16 + [6.0] * 16,
            "gen_pmin_kw": 5.0,
            "gen_pmax_kw": 40.0,
            "gen_cost_per_kwh": 0.35,
            "batt_capacity_kwh": 15.0,
            "batt_soc_min_kwh": 2.0,
            "batt_soc_max_kwh": 13.0,
            "batt_soc_initial_kwh": 7.5,
            "batt_p_charge_max_kw": 8.0,
            "batt_p_discharge_max_kw": 8.0,
            "shedding_penalty_per_kwh": 10.0,
        }
        resp = client.post("/api/v1/optimization/dispatch", json=payload)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["cost_total"] <= data["naive_cost_total"] + 1e-6
        assert data["gain_monetaire"] >= -1e-6
