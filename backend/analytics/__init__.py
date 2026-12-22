"""Module d'analyse énergétique VoltSense Analytics.

Regroupe :
- clustering.py  : profiling de charges journalières par K-means (scikit-learn).
- optimization.py : dispatch MILP (PuLP) avec comparaison à une baseline naive.
- pipeline.py    : orchestration légère simulator -> clustering -> dispatch.

Ce module est indépendant de `ai_model/predict_anomalies.py` (baseline existante)
et ne requiert ni broker MQTT, ni base de données PostgreSQL pour s'exécuter.
"""
from .clustering import LoadProfileClusterer, cluster_validation_report
from .optimization import DispatchOptimizer, DispatchResult, build_dispatch_problem

__all__ = [
    "LoadProfileClusterer",
    "cluster_validation_report",
    "DispatchOptimizer",
    "DispatchResult",
    "build_dispatch_problem",
]
