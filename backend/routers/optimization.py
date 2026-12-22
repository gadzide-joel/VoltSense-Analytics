"""
Routeur `/api/v1/optimization` : dispatch MILP du mini-réseau hybride.

Endpoint :
- POST /api/v1/optimization/dispatch — résout un problème de dispatch sur un
  horizon donné et le compare à une baseline naive. Ne requiert pas PostgreSQL.
"""
from __future__ import annotations

from fastapi import APIRouter, status

from ..analytics.optimization import DispatchOptimizer, DispatchParameters
from ..schemas_optimization import DispatchRequest, DispatchResponse

router = APIRouter(prefix="/api/v1/optimization", tags=["optimization"])


@router.post(
    "/dispatch",
    response_model=DispatchResponse,
    status_code=status.HTTP_200_OK,
    summary="Résoudre un problème de dispatch MILP (mini-réseau hybride)",
    description=(
        "Résout un dispatch optimal sur un horizon de 24h (défaut 96 pas à 15 min) "
        "avec un générateur thermique, une batterie et du solaire PV. Compare le coût "
        "MILP à une baseline naive (solaire > batterie > générateur, pas d'optimisation "
        "globale) pour quantifier le gain.\n\n"
        "Aucune base de données requise. Données d'entrée librement spécifiables."
    ),
    responses={
        422: {"description": "Erreur de validation des paramètres (Pydantic)."},
        400: {"description": "Problème MILP infaisable."},
    },
)
def solve_dispatch(request: DispatchRequest) -> DispatchResponse:
    params = DispatchParameters(
        n_time_steps=request.n_time_steps,
        dt_hours=request.dt_hours,
        load_priority_kw=request.load_priority_kw,
        load_non_priority_kw=request.load_non_priority_kw,
        solar_pv_kw=request.solar_pv_kw,
        gen_pmin_kw=request.gen_pmin_kw,
        gen_pmax_kw=request.gen_pmax_kw,
        gen_cost_per_kwh=request.gen_cost_per_kwh,
        gen_ramp_up_kw=request.gen_ramp_up_kw,
        gen_ramp_down_kw=request.gen_ramp_down_kw,
        gen_initial_kw=request.gen_initial_kw,
        batt_capacity_kwh=request.batt_capacity_kwh,
        batt_soc_min_kwh=request.batt_soc_min_kwh,
        batt_soc_max_kwh=request.batt_soc_max_kwh,
        batt_soc_initial_kwh=request.batt_soc_initial_kwh,
        batt_eta_charge=request.batt_eta_charge,
        batt_eta_discharge=request.batt_eta_discharge,
        batt_p_charge_max_kw=request.batt_p_charge_max_kw,
        batt_p_discharge_max_kw=request.batt_p_discharge_max_kw,
        shedding_penalty_per_kwh=request.shedding_penalty_per_kwh,
    )

    optimizer = DispatchOptimizer(params)
    comparison = optimizer.compare()
    milp = comparison["milp"]
    naive = comparison["naive"]

    if not milp.feasible:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "milp_infeasible",
                "message": "Le problème de dispatch MILP est infaisable avec ces paramètres.",
                "details": {
                    "n_time_steps": request.n_time_steps,
                    "solver_message": milp.solver_message,
                },
            },
        )

    return DispatchResponse(
        status=milp.status,
        feasible=milp.feasible,
        cost_total=milp.cost_total,
        cost_generator=milp.cost_generator,
        cost_shedding=milp.cost_shedding,
        n_time_steps=milp.n_time_steps,
        dt_hours=milp.dt_hours,
        schedules=milp.schedules,
        soc=milp.soc,
        naive_cost_total=naive.cost_total,
        gain_monetaire=comparison["gain_monetaire"],
        gain_pourcent=comparison["gain_pourcent"],
        solver_message=milp.solver_message,
    )
