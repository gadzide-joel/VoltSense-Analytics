"""Tests du pipeline d'analyse (sans base de données)."""
from __future__ import annotations

from backend.analytics.pipeline import run_pipeline


class TestPipeline:
    def test_run_pipeline_structure(self):
        res = run_pipeline(n_days=5, n_clusters=3, random_state=42)
        assert isinstance(res.cluster_report, list)
        assert len(res.cluster_report) >= 2
        assert res.n_clusters == 3
        assert res.cluster_labels.shape == (5,)
        comparison = res.dispatch_comparison
        # compare() retourne un dict avec des DispatchResult, pas des dicts bruts.
        milp = comparison["milp"]
        naive = comparison["naive"]
        assert milp.feasible is True
        assert naive.feasible is True
        assert comparison["gain_monetaire"] is not None
        assert "note" in comparison

    def test_pipeline_deterministic(self):
        r1 = run_pipeline(n_days=5, n_clusters=3, random_state=42)
        r2 = run_pipeline(n_days=5, n_clusters=3, random_state=42)
        assert list(r1.cluster_labels) == list(r2.cluster_labels)
        assert r1.dispatch_comparison["milp"].cost_total == r2.dispatch_comparison["milp"].cost_total
