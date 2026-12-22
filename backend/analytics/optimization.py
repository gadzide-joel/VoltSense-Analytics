"""
Dispatch MILP d'un mini-réseau hybride (PuLP).

Formulation mathématique (horizon T pas de temps, dt en heures) :

Ensembles
---------
t in {0, ..., T-1}          pas de temps (ex. 96 pour 24h à 15 min)
g in {G}                    générateur thermique unique
b in {B}                    batterie unique

Variables de décision
---------------------
Pg[t]        >= 0      puissance du générateur (kW)
ug[t] in {0,1}         générateur marche/arrêt
Pch[t]       >= 0      puissance de charge batterie (kW)
Pdis[t]      >= 0      puissance de décharge batterie (kW)
uch[t] in {0,1}        batterie en mode charge
udh[t] in {0,1}        batterie en mode décharge
SOC[t]                      état de charge batterie (kWh)
Pshed[t]     >= 0          shed de charge non prioritaire (kW)

Paramètres
----------
Lpri[t]  charge prioritaire (kW), Lnon[t]  charge non prioritaire (kW)
Psol[t]  production solaire disponible (kW)
Pgmin, Pgmax puissance min/max générateur (kW)
Cg       coût carburant générateur (monétaire/kWh)
RampUp, RampDn contraintes de rampe (kW/pas)
SOCmin, SOCmax, SOC0          borne min/max et SoC initial (kWh)
Ecap     capacité batterie (kWh)
etach, etadis rendements charge/décharge
Pchmax, Pdismax puissances charge/décharge max (kW)
Cshed      pénalité de shed (monétaire/kWh), >> Cg

Contraintes
-----------
1. Bilan de puissance :
   Pg[t] + Pdis[t] + Psol[t] = Lpri[t] + Lnon[t] - Pshed[t] + Pch[t]
2. Générateur : Pgmin*ug[t] <= Pg[t] <= Pgmax*ug[t]
3. Rampe : -RampDn <= Pg[t] - Pg[t-1] <= RampUp
4. Batterie : SOC[t+1] = SOC[t] + dt*(etach*Pch[t] - Pdis[t]/etadis)
5. SOCmin <= SOC[t] <= SOCmax, SOC[0] = SOC0
6. Anti-simultanéité :
   Pch[t] <= Pchmax*uch[t], Pdis[t] <= Pdismax*udh[t], uch[t] + udh[t] <= 1
7. Pshed[t] <= Lnon[t] (on ne shede que la charge non prioritaire)

Objectif
--------
Minimiser sum_t ( Cg*Pg[t]*dt + Cshed*Pshed[t]*dt )

Résultats
---------
- Coût total MILP
- Coût total baseline naive (priorité solaire > batterie > générateur, pas d'optimisation globale)
- Gain économique = coût naive - coût MILP

Remarques de rigueur
--------------------
- Un LP continu est résoluble en temps polynomial.
- Un MILP (variables binaires ug, uch, udh) est NP-difficile.
- 24h à 15 min = 96 pas de temps ; avec ~6 variables continues et 3 binaires par pas,
  le problème comporte plusieurs centaines de variables, pas "96 variables".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from pulp import (
    LpBinary,
    LpContinuous,
    LpMinimize,
    LpProblem,
    LpStatus,
    LpVariable,
    lpSum,
    value,
)


@dataclass
class DispatchResult:
    status: str
    cost_total: float
    cost_generator: float
    cost_shedding: float
    schedules: dict[str, list[float]]
    soc: list[float]
    feasible: bool
    solver_message: str
    n_time_steps: int
    dt_hours: float


@dataclass
class DispatchParameters:
    """Tous les paramètres du problème de dispatch (entrées de l'API)."""

    # Horizon
    n_time_steps: int = 96
    dt_hours: float = 0.25  # 15 minutes

    # Profils (listes de longueur n_time_steps)
    load_priority_kw: list[float] = field(default_factory=list)
    load_non_priority_kw: list[float] = field(default_factory=list)
    solar_pv_kw: list[float] = field(default_factory=list)

    # Générateur thermique
    gen_pmin_kw: float = 0.0
    gen_pmax_kw: float = 100.0
    gen_cost_per_kwh: float = 0.30
    gen_ramp_up_kw: float = 50.0
    gen_ramp_down_kw: float = 50.0
    gen_initial_kw: float = 0.0

    # Batterie
    batt_capacity_kwh: float = 50.0
    batt_soc_min_kwh: float = 5.0
    batt_soc_max_kwh: float = 45.0
    batt_soc_initial_kwh: float = 25.0
    batt_eta_charge: float = 0.92
    batt_eta_discharge: float = 0.92
    batt_p_charge_max_kw: float = 20.0
    batt_p_discharge_max_kw: float = 20.0

    # Pénalités
    shedding_penalty_per_kwh: float = 5.0  # >> gen_cost pour décourager le shed


def _pad_or_trim(values: list[float], n: int, fill: float = 0.0) -> list[float]:
    if len(values) >= n:
        return list(values[:n])
    return list(values) + [fill] * (n - len(values))


class DispatchOptimizer:
    """
    Résout le dispatch MILP d'un mini-réseau hybride avec PuLP (CBC solver embarqué).
    """

    def __init__(self, params: Optional[DispatchParameters] = None):
        self.params = params or DispatchParameters()
        self.T = self.params.n_time_steps
        self.dt = self.params.dt_hours

    def _build_variables(self, prob: LpProblem) -> dict:
        T = range(self.T)
        pg = LpVariable.dicts("Pg", T, lowBound=0, cat=LpContinuous)
        ug = LpVariable.dicts("ug", T, cat=LpBinary)
        pch = LpVariable.dicts("Pch", T, lowBound=0, cat=LpContinuous)
        pdis = LpVariable.dicts("Pdis", T, lowBound=0, cat=LpContinuous)
        uch = LpVariable.dicts("uch", T, cat=LpBinary)
        udh = LpVariable.dicts("udh", T, cat=LpBinary)
        soc = LpVariable.dicts("SOC", T, lowBound=0, cat=LpContinuous)
        pshed = LpVariable.dicts("Pshed", T, lowBound=0, cat=LpContinuous)
        return {
            "pg": pg, "ug": ug, "pch": pch, "pdis": pdis,
            "uch": uch, "udh": udh, "soc": soc, "pshed": pshed,
        }

    def optimize(self) -> DispatchResult:
        p = self.params
        T = self.T
        dt = self.dt
        idx = range(T)

        # Normalisation des entrées
        load_pri = _pad_or_trim(p.load_priority_kw, T)
        load_non = _pad_or_trim(p.load_non_priority_kw, T)
        solar = _pad_or_trim(p.solar_pv_kw, T)

        prob = LpProblem("VoltSense_Dispatch", LpMinimize)
        v = self._build_variables(prob)

        # --- Objectif ---
        cost_gen = lpSum(v["pg"][t] * p.gen_cost_per_kwh * dt for t in idx)
        cost_shed = lpSum(v["pshed"][t] * p.shedding_penalty_per_kwh * dt for t in idx)
        prob += cost_gen + cost_shed, "TotalCost"

        # --- 1. Bilan de puissance ---
        for t in idx:
            prob += (
                v["pg"][t] + v["pdis"][t] + solar[t]
                == load_pri[t] + load_non[t] - v["pshed"][t] + v["pch"][t],
                f"PowerBalance_{t}",
            )

        # --- 2. Générateur : borne min/max conditionnée par ug ---
        for t in idx:
            prob += v["pg"][t] >= p.gen_pmin_kw * v["ug"][t], f"GenMin_{t}"
            prob += v["pg"][t] <= p.gen_pmax_kw * v["ug"][t], f"GenMax_{t}"

        # --- 3. Rampe du générateur ---
        for t in idx:
            prev = p.gen_initial_kw if t == 0 else v["pg"][t - 1]
            prob += v["pg"][t] - prev <= p.gen_ramp_up_kw, f"RampUp_{t}"
            prob += prev - v["pg"][t] <= p.gen_ramp_down_kw, f"RampDown_{t}"

        # --- 4. Batterie : dynamique du SoC ---
        prob += v["soc"][0] == p.batt_soc_initial_kwh, "SOCInitial"
        for t in idx:
            if t < T - 1:
                prob += (
                    v["soc"][t + 1]
                    == v["soc"][t]
                    + dt * (p.batt_eta_charge * v["pch"][t] - v["pdis"][t] * (1.0 / p.batt_eta_discharge)),
                    f"SOCDynamics_{t}",
                )

        # --- 5. Bornes SoC ---
        for t in idx:
            prob += v["soc"][t] >= p.batt_soc_min_kwh, f"SOCMin_{t}"
            prob += v["soc"][t] <= p.batt_soc_max_kwh, f"SOCMax_{t}"

        # --- 6. Anti-simultanéité charge/décharge ---
        for t in idx:
            prob += v["pch"][t] <= p.batt_p_charge_max_kw * v["uch"][t], f"ChargeMax_{t}"
            prob += v["pdis"][t] <= p.batt_p_discharge_max_kw * v["udh"][t], f"DischargeMax_{t}"
            prob += v["uch"][t] + v["udh"][t] <= 1, f"NoSimultaneous_{t}"

        # --- 7. Shed limité à la charge non prioritaire ---
        for t in idx:
            prob += v["pshed"][t] <= load_non[t], f"ShedLimit_{t}"

        # --- Résolution ---
        prob.solve()
        status = LpStatus[prob.status]
        feasible = status in ("Optimal", "Not Solved") and prob.status == 1  # 1 = Optimal

        # Extraction des solutions
        schedules = {
            "Pg": [float(v["pg"][t].varValue or 0.0) for t in idx],
            "Pch": [float(v["pch"][t].varValue or 0.0) for t in idx],
            "Pdis": [float(v["pdis"][t].varValue or 0.0) for t in idx],
            "Pshed": [float(v["pshed"][t].varValue or 0.0) for t in idx],
            "ug": [float(v["ug"][t].varValue or 0.0) for t in idx],
            "uch": [float(v["uch"][t].varValue or 0.0) for t in idx],
            "udh": [float(v["udh"][t].varValue or 0.0) for t in idx],
        }
        soc = [float(v["soc"][t].varValue or 0.0) for t in idx]

        cost_total = float(value(prob.objective)) if prob.objective else float("nan")
        cost_generator = sum(schedules["Pg"][t] * p.gen_cost_per_kwh * dt for t in idx)
        cost_shedding = sum(schedules["Pshed"][t] * p.shedding_penalty_per_kwh * dt for t in idx)

        return DispatchResult(
            status=status,
            cost_total=cost_total,
            cost_generator=cost_generator,
            cost_shedding=cost_shedding,
            schedules=schedules,
            soc=soc,
            feasible=bool(feasible),
            solver_message=status,
            n_time_steps=T,
            dt_hours=dt,
        )

    def baseline_naive(self) -> DispatchResult:
        """
        Baseline naive (pas d'optimisation globale) :
        1. Solaire couvre la charge en priorité.
        2. Batterie décharge pour le complément (respect des bornes SoC).
        3. Générateur en appoint si besoin.
        4. Shed de charge non prioritaire en dernier recours.

        Retourne un DispatchResult au même format que optimize() pour comparaison.
        """
        p = self.params
        T = self.T
        dt = self.dt
        idx = range(T)

        load_pri = _pad_or_trim(p.load_priority_kw, T)
        load_non = _pad_or_trim(p.load_non_priority_kw, T)
        solar = _pad_or_trim(p.solar_pv_kw, T)

        pg = [0.0] * T
        pch = [0.0] * T
        pdis = [0.0] * T
        pshed = [0.0] * T
        soc = [0.0] * T
        ug = [0.0] * T
        uch = [0.0] * T
        udh = [0.0] * T

        soc_val = p.batt_soc_initial_kwh
        soc[0] = soc_val

        for t in idx:
            demand = load_pri[t] + load_non[t]
            available_solar = solar[t]
            residual = max(0.0, demand - available_solar)

            # 1. Décharge batterie (si besoin et SoC > min)
            discharge_needed = residual
            discharge_possible = min(
                discharge_needed,
                p.batt_p_discharge_max_kw,
                (soc_val - p.batt_soc_min_kwh) / (dt / p.batt_eta_discharge) if dt > 0 else 0.0,
            )
            discharge_possible = max(0.0, discharge_possible)
            pdis[t] = discharge_possible
            udh[t] = 1.0 if pdis[t] > 0 else 0.0
            soc_val -= dt * pdis[t] / p.batt_eta_discharge
            residual -= pdis[t]

            # 2. Générateur appoint (si encore un besoin et que le gen peut démarrer)
            if residual > 0 and p.gen_pmax_kw > 0:
                gen_power = min(residual, p.gen_pmax_kw)
                # Respect Pmin si on démarre
                if gen_power < p.gen_pmin_kw and p.gen_pmin_kw > 0:
                    gen_power = p.gen_pmin_kw
                pg[t] = gen_power
                ug[t] = 1.0
                residual -= pg[t]

            # 3. Shed de charge non prioritaire en dernier recours
            if residual > 0:
                pshed[t] = min(residual, load_non[t])
                residual -= pshed[t]

            soc[t] = soc_val
            # Pas de charge dans la naive (pas de surplus solaire stocké de façon optimisée)

        cost_generator = sum(pg[t] * p.gen_cost_per_kwh * dt for t in idx)
        cost_shedding = sum(pshed[t] * p.shedding_penalty_per_kwh * dt for t in idx)

        return DispatchResult(
            status="NaiveBaseline",
            cost_total=cost_generator + cost_shedding,
            cost_generator=cost_generator,
            cost_shedding=cost_shedding,
            schedules={
                "Pg": pg, "Pch": pch, "Pdis": pdis, "Pshed": pshed,
                "ug": ug, "uch": uch, "udh": udh,
            },
            soc=soc,
            feasible=True,
            solver_message="Heuristique naive (pas de solveur MILP)",
            n_time_steps=T,
            dt_hours=dt,
        )

    def compare(self) -> dict:
        """
        Exécute le MILP et la baseline naive, retourne les deux résultats
        ainsi que le gain économique quantifié.
        """
        milp = self.optimize()
        naive = self.baseline_naive()
        gain = naive.cost_total - milp.cost_total
        return {
            "milp": milp,
            "naive": naive,
            "gain_monetaire": gain,
            "gain_pourcent": (gain / naive.cost_total * 100.0) if naive.cost_total > 0 else None,
            "note": "Données d'entrée simulées — gain indicatif à valider sur données réelles.",
        }


def build_dispatch_problem(
    load_priority_kw: list[float],
    load_non_priority_kw: list[float],
    solar_pv_kw: list[float],
    **kwargs,
) -> DispatchOptimizer:
    """
    Fabrique un DispatchOptimizer à partir de listes de profils.
    """
    params = DispatchParameters(
        load_priority_kw=load_priority_kw,
        load_non_priority_kw=load_non_priority_kw,
        solar_pv_kw=solar_pv_kw,
        **kwargs,
    )
    return DispatchOptimizer(params)
