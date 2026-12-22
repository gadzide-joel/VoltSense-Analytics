"""
Pipeline légère : profils simulateur -> clustering K-means -> dispatch MILP.

Ce module lie les briques sans dépendance forte : il peut générer ses propres
profils synthétiques si `simulator` est indisponible.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

try:
    from simulator.profiles import build_default_profiles
except ImportError:  # pragma: no cover - simulator optionnel dans certains env
    build_default_profiles = None  # type: ignore[assignment]

from .clustering import LoadProfileClusterer, cluster_validation_report
from .optimization import DispatchOptimizer, DispatchParameters, build_dispatch_problem


@dataclass
class PipelineResult:
    cluster_report: list[dict]
    cluster_labels: np.ndarray
    n_clusters: int
    dispatch_comparison: dict
    note: str


def generate_daily_profiles(
    n_days: int = 7, n_steps: int = 96, seed: int = 42
) -> np.ndarray:
    """
    Génère `n_days` profils journaliers synthétiques (forme (n_days, n_steps)).
    Utilise `simulator.profiles` si disponible, sinon un générateur interne.
    """
    rng = np.random.default_rng(seed)

    if build_default_profiles is not None:
        profiles = build_default_profiles()
        # On synthétise n_days jours à partir des 3 profils de base + bruit.
        base = np.array(
            [
                _profile_to_hourly_curve(p, n_steps, rng)
                for p in profiles
            ]
        )
        # Réplication avec variations pour obtenir n_days jours.
        days = []
        for i in range(n_days):
            base_idx = i % len(base)
            noise = rng.normal(0.0, 0.05, size=n_steps)
            day = base[base_idx] * (1.0 + noise)
            days.append(np.maximum(day, 0.0))
        return np.vstack(days)

    # Générateur interne de secours.
    t = np.arange(n_steps) / n_steps * 24.0  # heures
    days = []
    for i in range(n_days):
        base = 300 + 1500 * np.exp(-((t - 20.0) ** 2) / 6.0) + 400 * np.exp(-((t - 8.0) ** 2) / 4.0)
        noise = rng.normal(0.0, 60.0, size=n_steps)
        days.append(np.maximum(base + noise, 50.0))
    return np.vstack(days)


def _profile_to_hourly_curve(
    profile, n_steps: int, rng: np.random.Generator
) -> np.ndarray:
    """Convertit un NodeProfile en courbe horaire approximative (96 pas)."""
    from datetime import datetime, timezone

    base_hour = 12.0  # midi comme référence de charge typique
    curve = []
    for step in range(n_steps):
        hour = step * 24.0 / n_steps
        # Forme résidentielle simplifiée à partir des paramètres du profil.
        load = profile.base_power_w / 1000.0 + (
            (profile.peak_power_w - profile.base_power_w) / 1000.0
        ) * np.exp(-((hour - base_hour) ** 2) / 5.0)
        curve.append(max(0.0, load + rng.normal(0.0, 0.1)))
    return np.array(curve)


def run_pipeline(
    n_days: int = 7,
    n_clusters: int = 3,
    random_state: int = 42,
    dispatch_params: Optional[DispatchParameters] = None,
) -> PipelineResult:
    """
    Exécute le pipeline complet :
    1. Génération de profils journaliers simulés.
    2. Clustering K-means + StandardScaler.
    3. Dispatch MILP sur le premier jour (profil représentatif).
    4. Comparaison MILP vs baseline naive.
    """
    profiles = generate_daily_profiles(n_days=n_days, seed=random_state)

    # --- Clustering ---
    clusterer = LoadProfileClusterer(n_clusters=n_clusters, random_state=random_state)
    result = clusterer.fit(profiles)
    validation = cluster_validation_report(
        profiles, k_min=2, k_max=max(3, n_clusters + 1), random_state=random_state
    )

    # --- Dispatch sur le premier jour (profil représentatif) ---
    first_day = profiles[0]
    n_steps = first_day.shape[0]
    dt_hours = 24.0 / n_steps

    # Charge prioritaire = 70% du profil, non prioritaire = 30%, solaire = courbe PV simple.
    t_hours = np.arange(n_steps) * dt_hours
    solar = np.maximum(0.0, 3.0 * np.sin(np.pi * (t_hours - 6.0) / 12.0))  # 06h-18h

    params = dispatch_params or DispatchParameters(
        n_time_steps=n_steps,
        dt_hours=dt_hours,
        load_priority_kw=(0.7 * first_day).tolist(),
        load_non_priority_kw=(0.3 * first_day).tolist(),
        solar_pv_kw=solar.tolist(),
    )
    optimizer = DispatchOptimizer(params)
    comparison = optimizer.compare()

    return PipelineResult(
        cluster_report=validation,
        cluster_labels=result.labels,
        n_clusters=result.n_clusters,
        dispatch_comparison=comparison,
        note=(
            "Toutes les données sont simulées. Les résultats de clustering et de dispatch "
            "sont indicatifs et doivent être validés sur des mesures réelles avant toute"
            " dimensionnement de mini-réseau."
        ),
    )
