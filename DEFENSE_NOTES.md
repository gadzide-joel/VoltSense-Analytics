"""
DEFENSE NOTES — VoltSense Analytics (Master Génie Électrique, mini-réseaux hybrides)

Document de soutenance concis, honnête et prêt pour un jury. Toutes les données
manipulées par ce projet sont SIMULÉES ; ce code est une plateforme de
développement et de démonstration, pas un système de production.


================================================================================
1. ARCHITECTURE GÉNÉRALE
================================================================================

VoltSense Analytics est une plateforme de supervision et d'optimisation de
mini-réseaux hybrides (solaire PV + batterie + générateur thermique) composée
de quatre briques :

- FastAPI (backend/main.py + backend/routers/) : API REST OpenAPI 3.1,
  gestion des équipements, ingestion de télémesures, agrégations temporelles
  (date_bin PostgreSQL 14+) et détection statistique d'anomalies.
- PostgreSQL (pg8000/SQLAlchemy) : stockage des données de télémesure et du
  référentiel équipement (TIMESTAMPTZ, index composite, contraintes CHECK).
- Simulateur IoT/MQTT (simulator/) : nœuds ESP32 simulés, publication QoS 1,
  LWT, fallback HTTP, machine à états.
- Analyse énergétique (backend/analytics/) : clustering K-means des profils de
  charge, dispatch MILP (PuLP), pipeline d'orchestration.

L'ancien simulateur HTTP (`simulateur.py`) et le module de détection d'anomalies
(`ai_model/predict_anomalies.py`) sont conservés en baseline pour garantir la
rétrocompatibilité.


================================================================================
2. JUSTIFICATION DE CHAQUE BRIQUE
================================================================================

2.1 FastAPI + PostgreSQL
--------------------------
- FastAPI fournit la validation automatique des requêtes/réponses (Pydantic v2),
  la documentation OpenAPI interactive et des performances adaptées à une API
  IoT légère.
- PostgreSQL stocke les séries temporelles avec TIMESTAMPTZ pour éviter tout
  problème de fuseau horaire entre les nœuds ESP32, le simulateur et le backend.
- Index composite `ix_telemetries_device_id_timestamp_desc (device_id, timestamp
  DESC)` : couvre les filtres `device_id = ?` et `timestamp BETWEEN ? AND ?
  ORDER BY timestamp DESC` par son préfixe gauche. Un index simple sur
  `device_id` est donc redondant et retiré.

2.2 MQTT (paho-mqtt 2.x)
--------------------------
- QoS 1 ("au moins une fois") : meilleure garantie que QoS 0 pour la télémétrie
  critique, sans le surcoût du protocole 4-étapes de QoS 2.
- LWT (Last Will and Testament) : le broker publie automatiquement
  `status: offline` sur `voltsense/system/status` si un nœud est coupé
  brutalement. Une déconnexion propre (SIGINT) ne déclenche pas le LWT.
- Reconnexion avec backoff exponentiel + jitter : évite le "thundering herd"
  à la reprise du broker.
- Buffer mémoire borné (FIFO, 500 messages) : absorbe les coupures temporaires
  broker ou API. Limite : volatil en cas de crash brutal du processus.

2.3 Clustering K-means (backend/analytics/clustering.py)
---------------------------------------------------------
- StandardScaler appliqué OBLIGATOIREMENT avant K-means pour éviter que les
  plages de valeurs (W vs kWh) ne biaisent les distances euclidiennes.
- Métriques de validation : inertie (méthode du coude/elbow) et score de
  silhouette pour choisir le nombre de clusters.
- AVERTISSEMENT : données 100 % simulées — le clustering est indicatif, non un
  mesurage de terrain.

2.4 Dispatch MILP (backend/analytics/optimization.py)
------------------------------------------------------
- Formulation : minimiser le coût total (carburant générateur + pénalité de shed
  de charge non prioritaire) sur un horizon de 24h à 15 min (96 pas).
- Variables par pas : Pg (générateur), ug (binaire on/off), Pch, Pdis, uch, udh
  (batterie + binaires anti-simultanéité), SOC, Pshed (shed).
- Contraintes : bilan de puissance, bornes Pmin/Pmax et rampe du générateur,
  dynamique du SoC, bornes SoC min/max, anti-simultanéité charge/décharge,
  shed limité à la charge non prioritaire.
- Comparaison systématique avec une baseline naive (solaire > batterie >
  générateur, pas d'optimisation globale) pour quantifier le gain.


================================================================================
3. RIGUEUR MATHÉMATIQUE
================================================================================

- LP continu (programmation linéaire) : résoluble en temps polynomial (algorithmes
  de simplex ou point intérieur).
- MILP (programmation linéaire en nombres entiers mixtes) : NP-difficile. La
  présence des variables binaires ug[t], uch[t], udh[t] rend le problème
  combinatoire.
- 24h au pas de 15 min = 96 pas de temps. Avec ~6 variables continues et 3
  binaires par pas, le problème comporte plusieurs centaines de variables — ce
  n'est PAS "96 variables" au total.
- Le solveur CBC embarqué dans PuLP fournit un certificat d'optimalité quand le
  problème est réalisable et borné.


================================================================================
4. LIMITES ASSUMÉES (à déclarer au jury)
================================================================================

1. Données 100 % simulées : les profils de charge, solaire et température sont
   générés par `simulator/profiles.py`. Aucun capteur ESP32 réel n'est connecté.
2. Pas de contrainte `UNIQUE(message_id)` en base de données pour l'idempotence
   des messages MQTT en doublon (QoS 1 peut livrer un doublon si le PUBACK est
   perdu). À ajouter en production.
3. Buffer mémoire non persistant : crash brutal (SIGKILL/coupure secteur) =
   perte des messages non purgés. Pas de stockage sur disque.
4. `date_bin` nécessite PostgreSQL 14+.
5. Pas de TLS ni d'authentification activés par défaut en développement
   (broker Mosquitto sur le port 1883, clair). À durcir avant tout déploiement.
6. Le mot de passe PostgreSQL historique présent dans les anciens commits Git
   doit être changé si le dépôt est rendu public.
7. Le simulateur et le pont MQTT s'arrêtent proprement sur SIGINT/SIGTERM, mais
   ne gèrent pas le redémarrage automatique du processus après crash.


================================================================================
5. COMMANDES DE VALIDATION
================================================================================

Installer les dépendances :
    .\venv\Scripts\python.exe -m pip install -r requirements.txt

Lancer les tests (sans broker ni PostgreSQL) :
    .\venv\Scripts\python.exe -m pytest

Lancer l'API :
    .\venv\Scripts\python.exe -m uvicorn backend.main:app --reload

Documentation OpenAPI :
    http://127.0.0.1:8000/docs


================================================================================
6. RÉTROCOMPATIBILITÉ
================================================================================

- `simulateur.py` inchangé (endpoints `/api/v1/telemetry` conservés dans
  `backend/routers/telemetry.py`).
- `ai_model/predict_anomalies.py` inchangé (baseline de détection d'anomalies).
- `dashboard.html` inchangé (CORS conservé pour le frontend existant).
