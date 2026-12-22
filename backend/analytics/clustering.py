"""
Profiling de charges journalières par K-means (scikit-learn).

Entrées : profils journaliers simulés (forme (n_jours, 96 pas à 15 min)).
Sorties : assignation de cluster, centroïdes, métriques de validation
(inertie / elbow, score de silhouette).

AVERTISSEMENT : les données d'entrée sont 100 % simulées. Les résultats de
clustering ne constituent en aucun cas une mesure de terrain ni une prévision
fiable de la demande réelle d'un mini-réseau.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler


@dataclass
class ClusterResult:
    labels: np.ndarray
    centroids: np.ndarray
    inertia: float
    silhouette: Optional[float]
    n_clusters: int
    scaled_profiles: np.ndarray
    scaler: StandardScaler


def cluster_validation_report(
    profiles: np.ndarray, k_min: int = 2, k_max: int = 8, random_state: int = 42
) -> list[dict]:
    """
    Calcule inertie et score de silhouette pour chaque k dans [k_min, k_max].
    Utile pour la méthode du coude ("elbow") et le choix du nombre de clusters.
    """
    scaler = StandardScaler()
    scaled = scaler.fit_transform(profiles)

    report: list[dict] = []
    for k in range(k_min, k_max + 1):
        km = KMeans(n_clusters=k, random_state=random_state, n_init=10)
        labels = km.fit_predict(scaled)
        inertia = float(km.inertia_)
        sil = float(silhouette_score(scaled, labels)) if k > 1 and len(set(labels)) > 1 else None
        report.append(
            {
                "k": k,
                "inertia": inertia,
                "silhouette": sil,
                "n_samples": int(profiles.shape[0]),
                "note": "Données simulées — valeurs à interpréter avec précaution.",
            }
        )
    return report


class LoadProfileClusterer:
    """
    Regroupe des profils journaliers de charge en k clusters via K-means.

    StandardScaler est appliqué OBLIGATOIREMENT avant le clustering afin
    d'éviter que les plages de valeurs (puissance en W vs énergie en kWh) ne
    biaisent les distances euclidiennes.
    """

    def __init__(self, n_clusters: int = 3, random_state: int = 42, n_init: int = 10):
        if n_clusters < 1:
            raise ValueError("n_clusters doit être >= 1.")
        self.n_clusters = n_clusters
        self.random_state = random_state
        self.n_init = n_init
        self.scaler = StandardScaler()
        self.model: Optional[KMeans] = None
        self.scaled_profiles: Optional[np.ndarray] = None

    def fit(self, daily_profiles: np.ndarray) -> ClusterResult:
        """
        Ajuste K-means sur les profils fournis.

        Parameters
        ----------
        daily_profiles : np.ndarray
            Tableau de forme (n_jours, n_pas_temporels), typiquement 96 pas
            pour un horizon de 24h à 15 min.
        """
        arr = np.asarray(daily_profiles, dtype=float)
        if arr.ndim != 2:
            raise ValueError("daily_profiles doit être de forme (n_jours, n_pas_temporels).")
        if arr.shape[0] < self.n_clusters:
            raise ValueError(
                f"Nombre de jours ({arr.shape[0]}) inférieur à n_clusters ({self.n_clusters})."
            )

        self.scaled_profiles = self.scaler.fit_transform(arr)
        self.model = KMeans(
            n_clusters=self.n_clusters,
            random_state=self.random_state,
            n_init=self.n_init,
        )
        labels = self.model.fit_predict(self.scaled_profiles)

        silhouette: Optional[float] = None
        if self.n_clusters > 1 and len(set(labels.tolist())) > 1:
            silhouette = float(silhouette_score(self.scaled_profiles, labels))

        return ClusterResult(
            labels=labels,
            centroids=self.model.cluster_centers_,
            inertia=float(self.model.inertia_),
            silhouette=silhouette,
            n_clusters=self.n_clusters,
            scaled_profiles=self.scaled_profiles,
            scaler=self.scaler,
        )

    def predict(self, daily_profiles: np.ndarray) -> np.ndarray:
        """Assigne des clusters à de nouveaux profils (nécessite un fit préalable)."""
        if self.model is None:
            raise RuntimeError("Appelez fit() avant predict().")
        arr = np.asarray(daily_profiles, dtype=float)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        scaled = self.scaler.transform(arr)
        return self.model.predict(scaled)

    def cluster_centroids_in_original_space(self) -> Optional[np.ndarray]:
        """Retourne les centroïdes ramenés dans l'espace original (inverse du scaler)."""
        if self.model is None or self.scaled_profiles is None:
            return None
        return self.scaler.inverse_transform(self.model.cluster_centers_)
