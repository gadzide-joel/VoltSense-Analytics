"""Tests de clustering K-means (données simulées, sans base de données)."""
from __future__ import annotations

import numpy as np
import pytest

from backend.analytics.clustering import LoadProfileClusterer, cluster_validation_report


class TestClusterValidationReport:
    def test_report_shape_and_bounds(self):
        rng = np.random.default_rng(0)
        profiles = rng.normal(0, 1, size=(20, 24))
        report = cluster_validation_report(profiles, k_min=2, k_max=4, random_state=42)
        assert len(report) == 3
        for entry in report:
            assert set(entry.keys()) >= {"k", "inertia", "silhouette", "n_samples"}
            assert entry["inertia"] >= 0
            assert entry["n_samples"] == 20
            if entry["k"] > 1:
                assert entry["silhouette"] is not None
                assert -1.0 <= entry["silhouette"] <= 1.0

    def test_inertia_decreases_with_k(self):
        rng = np.random.default_rng(1)
        profiles = rng.normal(0, 1, size=(30, 12))
        report = cluster_validation_report(profiles, k_min=2, k_max=6, random_state=42)
        inertias = [e["inertia"] for e in report]
        assert inertias == sorted(inertias, reverse=True), "L'inertie doit diminuer quand k augmente."


class TestLoadProfileClusterer:
    def test_fit_predict_shapes(self):
        rng = np.random.default_rng(2)
        profiles = rng.normal(100, 20, size=(15, 96))
        c = LoadProfileClusterer(n_clusters=3, random_state=42)
        result = c.fit(profiles)
        assert result.labels.shape == (15,)
        assert result.centroids.shape == (3, 96)
        assert result.n_clusters == 3
        assert result.inertia >= 0

    def test_reproducibility(self):
        rng = np.random.default_rng(3)
        profiles = rng.normal(100, 20, size=(15, 96))
        c1 = LoadProfileClusterer(n_clusters=3, random_state=42)
        c2 = LoadProfileClusterer(n_clusters=3, random_state=42)
        r1 = c1.fit(profiles)
        r2 = c2.fit(profiles)
        np.testing.assert_array_equal(r1.labels, r2.labels)
        assert r1.inertia == r2.inertia

    def test_predict_after_fit(self):
        rng = np.random.default_rng(4)
        profiles = rng.normal(100, 20, size=(15, 96))
        c = LoadProfileClusterer(n_clusters=3, random_state=42)
        c.fit(profiles)
        new = rng.normal(100, 20, size=(3, 96))
        labels = c.predict(new)
        assert labels.shape == (3,)
        assert set(labels.tolist()) <= {0, 1, 2}

    def test_predict_without_fit_raises(self):
        c = LoadProfileClusterer(n_clusters=3)
        with pytest.raises(RuntimeError):
            c.predict(np.zeros((2, 96)))

    def test_n_clusters_more_than_samples_raises(self):
        c = LoadProfileClusterer(n_clusters=10)
        with pytest.raises(ValueError):
            c.fit(np.zeros((5, 96)))

    def test_silhouette_none_for_single_cluster(self):
        rng = np.random.default_rng(5)
        profiles = rng.normal(100, 20, size=(10, 96))
        c = LoadProfileClusterer(n_clusters=1, random_state=42)
        result = c.fit(profiles)
        assert result.silhouette is None

    def test_centroids_in_original_space(self):
        rng = np.random.default_rng(6)
        profiles = rng.normal(100, 20, size=(12, 96))
        c = LoadProfileClusterer(n_clusters=3, random_state=42)
        c.fit(profiles)
        orig = c.cluster_centroids_in_original_space()
        assert orig is not None
        assert orig.shape == (3, 96)
