# VoltSense Analytics

VoltSense Analytics est une plateforme de supervision et d'optimisation d'un mini-réseau hybride (solaire photovoltaïque, batterie, générateur thermique). Le dépôt rassemble une API FastAPI, une base PostgreSQL pour les télémesures, un solveur de dispatch MILP (PuLP/CBC), un simulateur de nœuds IoT et un tableau de bord HTML autonome.

Projet réalisé par **Komi Joël Gadzide**, étudiant ingénieur en génie électrique à l'École Polytechnique de Lomé.

## Données simulées

Toutes les données affichées par ce projet sont simulées : les profils de charge, la production solaire et les relevés sont générés par le simulateur. Aucun capteur réel (ESP32 ou autre) n'est connecté. Le dépôt sert de plateforme de développement, de démonstration et de soutenance ; ce n'est pas un système de production.

## Composants du dépôt

- **API FastAPI** (`backend/main.py`, `backend/routers/`) : gestion des équipements (`/api/v1/devices`), ingestion et lecture des télémesures brutes ou agrégées (`1m`, `15m`, `1h`), détection d'anomalies, dispatch MILP, vérification `/health` et documentation OpenAPI sur `/docs`.
- **Optimisation MILP** (`backend/analytics/optimization.py`, `POST /api/v1/optimization/dispatch`) : dispatch sur 24 h au pas de 15 min (96 pas) avec PuLP et le solveur CBC. Le résultat est comparé à une baseline naïve (solaire, puis batterie, puis générateur, sans optimisation globale). Cette partie fonctionne sans PostgreSQL.
- **Télémétrie et anomalies** (`backend/routers/devices.py`, `backend/routers/telemetry.py`, `backend/routers/analytics.py`, `backend/sql/analytics_queries.sql`) : stockage des relevés et détection statistique z-score / IQR dans PostgreSQL 14+ (agrégations temporelles avec `date_bin`). Ces fonctionnalités nécessitent une base disponible ; sinon l'API répond 503.
- **Analyse des profils** (`backend/analytics/clustering.py`, `backend/analytics/pipeline.py`) : regroupement K-means de profils journaliers simulés (StandardScaler, inertie, score de silhouette) et enchaînement profils, clustering puis dispatch MILP.
- **Simulateur** (`simulator/`) : nœuds simulés avec publication MQTT (QoS 1, LWT), repli HTTP, buffer borné et machine à états. L'ancien script `simulateur.py` et le module `ai_model/predict_anomalies.py` (Isolation Forest et régression linéaire) sont conservés pour la rétrocompatibilité.
- **Tableau de bord** (`dashboard_deepseek.html` et variante démo guidée `dashboard_deepseek_pages.html`) : page HTML/CSS/JS autonome, sans bibliothèque externe ni CDN. Elle comporte trois onglets : **Dispatch MILP 24 h**, **Télémétrie & équipements**, **Anomalies**. Le fichier `dashboard.html` est l'ancienne interface conservée dans le dépôt.
- **Tests** (`tests/`) : suite pytest couvrant l'API, le dispatch MILP, le clustering, le pipeline, le simulateur et l'intégration.
- **Notes de soutenance** (`DEFENSE_NOTES.md`) : formulation du problème, choix techniques et limites assumées.

## Arborescence simplifiée

```text
VoltSense-Analytics/
├── backend/
│   ├── main.py                     # Point d'entrée FastAPI
│   ├── routers/                    # devices, telemetry, analytics, optimization
│   ├── analytics/                  # optimization.py, clustering.py, pipeline.py
│   ├── sql/analytics_queries.sql
│   ├── database.py, models.py, schemas.py, schemas_optimization.py
├── simulator/                      # Simulateur IoT/MQTT (runner, client MQTT, buffer, états)
├── ai_model/predict_anomalies.py
├── tests/                          # Tests pytest
├── config.py                       # Configuration Pydantic Settings
├── requirements.txt
├── .env.example
├── simulateur.py                   # Ancien simulateur HTTP
├── dashboard_deepseek.html         # Tableau de bord autonome (usage local avec API)
├── dashboard_deepseek_pages.html   # Variante avec bandeau guide démo hors ligne (GitHub Pages)
├── dashboard.html                  # Ancienne interface
├── DEFENSE_NOTES.md
├── README.md
└── README_PAGES.md                 # Présente variante de documentation avec guide de démo en ligne
```

## Prérequis

- Python 3.12.
- PostgreSQL 14 ou plus récent pour la télémétrie et les anomalies (`date_bin`).
- Un broker MQTT (par exemple Mosquitto) est optionnel : le simulateur peut fonctionner en repli HTTP.
- Le dispatch MILP et la majorité des tests ne nécessitent ni PostgreSQL ni broker.

## Installation

Sous Windows (PowerShell), depuis la racine du dépôt :

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Renseigner ensuite les valeurs utiles dans `.env` (notamment `DATABASE_URL`). Le fichier `.env` est ignoré par Git et ne doit jamais être versionné.

## Lancer l'API

```powershell
python -m uvicorn backend.main:app --reload
```

Si l'environnement virtuel n'est pas activé :

```powershell
.\venv\Scripts\python.exe -m uvicorn backend.main:app --reload
```

- Documentation OpenAPI : `http://127.0.0.1:8000/docs`
- Vérification de l'API et de PostgreSQL : `http://127.0.0.1:8000/health` (réponse 503 si PostgreSQL est indisponible ; l'endpoint de dispatch MILP reste utilisable).

## Lancer le simulateur

```powershell
python -m simulator
```

Options utiles : `--no-mqtt` pour le repli HTTP seul, `--iterations N` pour un nombre limité de cycles, `--interval S` pour l'intervalle en secondes. L'ancien script `python simulateur.py` envoie aussi des relevés simulés à `/api/v1/telemetry`.

## Ouvrir le tableau de bord

### 1. En ligne sans backend (GitHub Pages - recommandé pour visite rapide)

Ouvre le fichier **`dashboard_deepseek_pages.html`** (dans le navigateur ou sur GitHub Pages).

Sans serveur FastAPI (`127.0.0.1:8000`) ni PostgreSQL actif, un **bandeau de démarrage tout en haut de la page** indique immédiatement quoi faire :

- **Clique sur `Charger la démo précalculée` / `Load precomputed demo`** pour charger le jeu de données simulées embarqué (aucun appel réseau requis).

Une fois la démo chargée, voici **quoi cliquer pour voir quoi** :

- **Onglet 1 - `Dispatch MILP 24 h`** : comparaison du dispatch optimal PuLP/CBC sur 24 h face à la baseline naïve, courbe de charge/PV/batterie/générateur, coût total, gain et énergie délestée.
- **Onglet 2 - `Télémétrie & équipements`** : état du nœud simulé et exemples de séries temporelles hors ligne.
- **Onglet 3 - `Anomalies`** : deux exemples précalculés de détection statistique (**z-score** et **IQR**) sur données simulées.

### 2. En local avec l'API FastAPI (données en direct)

Ouvre **`dashboard_deepseek.html`** dans un navigateur après avoir lancé l'API locale sur `http://127.0.0.1:8000` :

- L'onglet **Dispatch MILP 24 h** fonctionne **sans PostgreSQL**.
- Les onglets **Télémétrie & équipements** et **Anomalies** nécessitent **PostgreSQL** (sinon l'API renvoie 503).
- Toutes les données affichées sont simulées.

## Tests

```powershell
.\venv\Scripts\python.exe -m pytest
```

ou, après activation de l'environnement :

```powershell
python -m pytest
```

Les tests ne demandent ni broker ni PostgreSQL pour la majorité d'entre eux. Les tests d'intégration liés à la base de données sont sautés lorsque PostgreSQL n'est pas disponible. Les limites et les choix de conception à présenter en soutenance sont détaillés dans `DEFENSE_NOTES.md`.

## Auteur

**Komi Joël Gadzide** - étudiant ingénieur en génie électrique, École Polytechnique de Lomé.
