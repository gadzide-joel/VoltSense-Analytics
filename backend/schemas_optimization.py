"""
Schémas Pydantic v2 pour l'endpoint de dispatch MILP.
Toutes les listes de profils ont une longueur égale à `n_time_steps`
(96 par défaut pour 24h à 15 min).
"""
from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DispatchRequest(BaseModel):
    """Requête de test de dispatch sur un horizon donné (sans base de données)."""

    n_time_steps: int = Field(
        default=96,
        ge=1,
        le=2016,
        description="Nombre de pas de temps (96 = 24h à 15 min).",
    )
    dt_hours: float = Field(
        default=0.25,
        gt=0,
        le=24,
        description="Durée d'un pas de temps en heures (0.25 = 15 min).",
    )

    # Profils de longueur n_time_steps
    load_priority_kw: List[float] = Field(
        default_factory=list,
        description="Charge prioritaire (kW) à chaque pas de temps.",
    )
    load_non_priority_kw: List[float] = Field(
        default_factory=list,
        description="Charge non prioritaire, sheddable (kW).",
    )
    solar_pv_kw: List[float] = Field(
        default_factory=list,
        description="Production solaire PV disponible (kW).",
    )

    # Générateur thermique
    gen_pmin_kw: float = Field(default=0.0, ge=0, description="Puissance min générateur (kW).")
    gen_pmax_kw: float = Field(default=100.0, gt=0, description="Puissance max générateur (kW).")
    gen_cost_per_kwh: float = Field(default=0.30, gt=0, description="Coût carburant (monétaire/kWh).")
    gen_ramp_up_kw: float = Field(default=50.0, ge=0, description="Rampe montante (kW/pas).")
    gen_ramp_down_kw: float = Field(default=50.0, ge=0, description="Rampe descendante (kW/pas).")
    gen_initial_kw: float = Field(default=0.0, ge=0, description="Puissance initiale du générateur (kW).")

    # Batterie
    batt_capacity_kwh: float = Field(default=50.0, gt=0, description="Capacité batterie (kWh).")
    batt_soc_min_kwh: float = Field(default=5.0, ge=0, description="SoC min batterie (kWh).")
    batt_soc_max_kwh: float = Field(default=45.0, gt=0, description="SoC max batterie (kWh).")
    batt_soc_initial_kwh: float = Field(default=25.0, ge=0, description="SoC initial batterie (kWh).")
    batt_eta_charge: float = Field(default=0.92, gt=0, le=1, description="Rendement charge.")
    batt_eta_discharge: float = Field(default=0.92, gt=0, le=1, description="Rendement décharge.")
    batt_p_charge_max_kw: float = Field(default=20.0, gt=0, description="Puissance charge max (kW).")
    batt_p_discharge_max_kw: float = Field(default=20.0, gt=0, description="Puissance décharge max (kW).")

    # Pénalité
    shedding_penalty_per_kwh: float = Field(
        default=5.0, gt=0, description="Pénalité de shed (monétaire/kWh, >> coût générateur)."
    )

    @field_validator(
        "load_priority_kw",
        "load_non_priority_kw",
        "solar_pv_kw",
        mode="after",
    )
    @classmethod
    def _pad_profiles(cls, values: List[float], info) -> List[float]:
        n = info.data.get("n_time_steps", 96)
        if len(values) > n:
            return values[:n]
        return values + [0.0] * (n - len(values))

    @field_validator("batt_soc_max_kwh")
    @classmethod
    def _soc_max_gt_min(cls, v, info):
        if info.data.get("batt_soc_min_kwh", 0) >= v:
            raise ValueError("batt_soc_max_kwh doit être strictement supérieur à batt_soc_min_kwh.")
        return v

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "n_time_steps": 96,
                "dt_hours": 0.25,
                "load_priority_kw": [1.2] * 96,
                "load_non_priority_kw": [0.5] * 96,
                "solar_pv_kw": [0.0] * 48 + [2.0] * 48,
                "gen_pmin_kw": 10.0,
                "gen_pmax_kw": 50.0,
                "gen_cost_per_kwh": 0.35,
                "batt_capacity_kwh": 20.0,
                "batt_soc_min_kwh": 2.0,
                "batt_soc_max_kwh": 18.0,
                "batt_soc_initial_kwh": 10.0,
                "shedding_penalty_per_kwh": 5.0,
            }
        }
    )


class ScheduleEntry(BaseModel):
    """Valeur d'une variable de décision à un pas de temps."""

    t: int = Field(..., ge=0, description="Index du pas de temps.")
    value: float = Field(..., description="Valeur de la variable.")


class DispatchResponse(BaseModel):
    """Résultat du dispatch MILP avec comparaison à la baseline naive."""

    status: str = Field(..., description="Statut du solveur (Optimal, Infeasible, etc.).")
    feasible: bool = Field(..., description="Le problème est-il réalisable ?")
    cost_total: float = Field(..., description="Coût total MILP (monétaire).")
    cost_generator: float = Field(..., description="Coût carburant générateur.")
    cost_shedding: float = Field(..., description="Coût de shed de charge.")
    n_time_steps: int = Field(..., description="Nombre de pas de temps.")
    dt_hours: float = Field(..., description="Durée d'un pas en heures.")
    schedules: dict[str, List[float]] = Field(..., description="Trajets optimaux par variable.")
    soc: List[float] = Field(..., description="Évolution du SoC batterie (kWh).")

    naive_cost_total: float = Field(..., description="Coût total de la baseline naive.")
    gain_monetaire: float = Field(..., description="Gain MILP vs naive (monétaire).")
    gain_pourcent: Optional[float] = Field(
        default=None, description="Gain en pourcentage (None si coût naive nul)."
    )

    solver_message: str = Field(..., description="Message du solveur PuLP/CBC.")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": "Optimal",
                "feasible": True,
                "cost_total": 42.5,
                "cost_generator": 40.0,
                "cost_shedding": 2.5,
                "n_time_steps": 96,
                "dt_hours": 0.25,
                "schedules": {
                    "Pg": [0.0, 10.0, 10.0],
                    "Pdis": [0.0, 0.0, 5.0],
                    "Pshed": [0.0, 0.0, 0.0],
                    "ug": [0.0, 1.0, 1.0],
                },
                "soc": [10.0, 9.5, 8.0],
                "naive_cost_total": 55.0,
                "gain_monetaire": 12.5,
                "gain_pourcent": 22.7,
                "solver_message": "Optimal",
            }
        }
    )
