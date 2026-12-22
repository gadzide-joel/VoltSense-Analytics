"""Tests d'optimisation MILP (PuLP, sans base de données)."""
from __future__ import annotations

import pytest

from backend.analytics.optimization import (
    DispatchOptimizer,
    DispatchParameters,
    build_dispatch_problem,
)


class TestDispatchOptimizer:
    def test_simple_feasible_solution(self):
        params = DispatchParameters(
            n_time_steps=24,
            dt_hours=1.0,
            load_priority_kw=[10.0] * 24,
            load_non_priority_kw=[5.0] * 24,
            solar_pv_kw=[0.0] * 24,
            gen_pmin_kw=0.0,
            gen_pmax_kw=50.0,
            gen_cost_per_kwh=0.30,
            batt_capacity_kwh=10.0,
            batt_soc_min_kwh=1.0,
            batt_soc_max_kwh=9.0,
            batt_soc_initial_kwh=5.0,
            batt_p_charge_max_kw=5.0,
            batt_p_discharge_max_kw=5.0,
            shedding_penalty_per_kwh=5.0,
        )
        opt = DispatchOptimizer(params)
        res = opt.optimize()
        assert res.feasible
        assert res.status == "Optimal"
        assert res.cost_total >= 0
        assert len(res.soc) == 24

    def test_power_balance_respected(self):
        params = DispatchParameters(
            n_time_steps=12,
            dt_hours=0.5,
            load_priority_kw=[8.0] * 12,
            load_non_priority_kw=[4.0] * 12,
            solar_pv_kw=[2.0] * 12,
            gen_pmin_kw=0.0,
            gen_pmax_kw=30.0,
            gen_cost_per_kwh=0.30,
            batt_capacity_kwh=8.0,
            batt_soc_min_kwh=1.0,
            batt_soc_max_kwh=7.0,
            batt_soc_initial_kwh=4.0,
            batt_p_charge_max_kw=4.0,
            batt_p_discharge_max_kw=4.0,
            shedding_penalty_per_kwh=5.0,
        )
        opt = DispatchOptimizer(params)
        res = opt.optimize()
        assert res.feasible
        for t in range(12):
            lhs = res.schedules["Pg"][t] + res.schedules["Pdis"][t] + 2.0
            rhs = 8.0 + 4.0 - res.schedules["Pshed"][t] + res.schedules["Pch"][t]
            assert abs(lhs - rhs) < 1e-6, f"Déséquilibre à t={t}: {lhs} != {rhs}"

    def test_soc_bounds(self):
        params = DispatchParameters(
            n_time_steps=12,
            dt_hours=0.5,
            load_priority_kw=[10.0] * 12,
            load_non_priority_kw=[0.0] * 12,
            solar_pv_kw=[0.0] * 12,
            gen_pmin_kw=0.0,
            gen_pmax_kw=50.0,
            gen_cost_per_kwh=0.30,
            batt_capacity_kwh=10.0,
            batt_soc_min_kwh=2.0,
            batt_soc_max_kwh=8.0,
            batt_soc_initial_kwh=5.0,
            batt_p_charge_max_kw=4.0,
            batt_p_discharge_max_kw=4.0,
            shedding_penalty_per_kwh=5.0,
        )
        opt = DispatchOptimizer(params)
        res = opt.optimize()
        assert res.feasible
        for s in res.soc:
            assert 2.0 - 1e-6 <= s <= 8.0 + 1e-6

    def test_no_simultaneous_charge_discharge(self):
        params = DispatchParameters(
            n_time_steps=12,
            dt_hours=0.5,
            load_priority_kw=[5.0] * 12,
            load_non_priority_kw=[5.0] * 12,
            solar_pv_kw=[10.0] * 12,
            gen_pmin_kw=0.0,
            gen_pmax_kw=50.0,
            gen_cost_per_kwh=0.30,
            batt_capacity_kwh=20.0,
            batt_soc_min_kwh=2.0,
            batt_soc_max_kwh=18.0,
            batt_soc_initial_kwh=10.0,
            batt_p_charge_max_kw=10.0,
            batt_p_discharge_max_kw=10.0,
            shedding_penalty_per_kwh=5.0,
        )
        opt = DispatchOptimizer(params)
        res = opt.optimize()
        assert res.feasible
        for t in range(12):
            assert res.schedules["uch"][t] + res.schedules["udh"][t] <= 1 + 1e-6

    def test_milp_cost_le_naive(self):
        """Le coût MILP doit être <= coût baseline naive (MILP explore plus d'options)."""
        params = DispatchParameters(
            n_time_steps=48,
            dt_hours=0.5,
            load_priority_kw=[10.0] * 48,
            load_non_priority_kw=[5.0] * 48,
            solar_pv_kw=[0.0] * 24 + [5.0] * 24,
            gen_pmin_kw=5.0,
            gen_pmax_kw=40.0,
            gen_cost_per_kwh=0.35,
            batt_capacity_kwh=15.0,
            batt_soc_min_kwh=2.0,
            batt_soc_max_kwh=13.0,
            batt_soc_initial_kwh=7.5,
            batt_p_charge_max_kw=8.0,
            batt_p_discharge_max_kw=8.0,
            shedding_penalty_per_kwh=10.0,
        )
        opt = DispatchOptimizer(params)
        comparison = opt.compare()
        assert comparison["milp"].feasible
        assert comparison["naive"].feasible
        # Le MILP ne devrait pas coûter plus cher que la naive (la naive est une solution réalisable sous-optimale)
        assert comparison["milp"].cost_total <= comparison["naive"].cost_total + 1e-6
        assert comparison["gain_monetaire"] >= -1e-6

    def test_infeasible_when_shed_impossible(self):
        """Si la charge prioritaire dépasse tout ce qu'on peut fournir, infaisable."""
        params = DispatchParameters(
            n_time_steps=4,
            dt_hours=1.0,
            load_priority_kw=[1000.0] * 4,  # énorme
            load_non_priority_kw=[0.0] * 4,
            solar_pv_kw=[0.0] * 4,
            gen_pmin_kw=0.0,
            gen_pmax_kw=10.0,
            gen_cost_per_kwh=0.30,
            batt_capacity_kwh=5.0,
            batt_soc_min_kwh=1.0,
            batt_soc_max_kwh=4.0,
            batt_soc_initial_kwh=2.0,
            batt_p_charge_max_kw=5.0,
            batt_p_discharge_max_kw=5.0,
            shedding_penalty_per_kwh=5.0,
        )
        opt = DispatchOptimizer(params)
        res = opt.optimize()
        assert not res.feasible or res.status != "Optimal"


class TestBuildDispatchProblem:
    def test_factory_creates_optimizer(self):
        opt = build_dispatch_problem(
            load_priority_kw=[1.0, 2.0],
            load_non_priority_kw=[0.5, 0.5],
            solar_pv_kw=[0.0, 1.0],
            gen_pmax_kw=20.0,
        )
        assert isinstance(opt, DispatchOptimizer)
        res = opt.optimize()
        assert res.feasible
