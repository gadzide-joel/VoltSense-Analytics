-- VoltSense Analytics — Requêtes PostgreSQL de référence & migration manuelle
-- Cible : PostgreSQL 14+ (utilisation de `date_bin` pour les pas arbitraires 1m / 15m / 1h)

-- =============================================================================
-- 1. Agrégation temporelle par fenêtre de 15 minutes (compatible 1m / 15m / 1h)
--    Exploite l'index composite `ix_telemetries_device_id_timestamp_desc`.
-- =============================================================================
SELECT
    date_bin(INTERVAL '15 minutes', t.timestamp, TIMESTAMPTZ '1970-01-01 00:00:00+00') AS bucket_start,
    COUNT(*)                                       AS samples,
    ROUND(AVG(t.voltage)::numeric, 2)              AS avg_voltage,
    MIN(t.voltage)                                 AS min_voltage,
    MAX(t.voltage)                                 AS max_voltage,
    ROUND(AVG(t.power)::numeric, 2)                AS avg_power,
    MAX(t.power)                                   AS max_power,
    ROUND(AVG(t.frequency)::numeric, 3)            AS avg_frequency,
    ROUND(AVG(t.temperature)::numeric, 2)          AS avg_temperature,
    ROUND(AVG(t.soc)::numeric, 2)                  AS avg_soc,
    ROUND(AVG(t.production_kw)::numeric, 3)        AS avg_production_kw
FROM telemetries AS t
WHERE t.device_id = :device_id
  AND t.timestamp >= :from_ts
  AND t.timestamp <= :to_ts
GROUP BY bucket_start
ORDER BY bucket_start DESC;


-- =============================================================================
-- 2. Détection d'anomalies par Z-score (par équipement, seuil classique |z| >= 3)
--    `NULLIF(..., 0)` évite la division par zéro sur série constante.
-- =============================================================================
WITH windowed AS (
    SELECT
        t.id,
        t.device_id,
        t.timestamp,
        t.voltage AS value,
        AVG(t.voltage) OVER (PARTITION BY t.device_id)         AS mean_val,
        STDDEV_SAMP(t.voltage) OVER (PARTITION BY t.device_id) AS std_val
    FROM telemetries AS t
    WHERE t.voltage IS NOT NULL
      AND t.timestamp >= :from_ts
      AND t.timestamp <= :to_ts
)
SELECT
    id,
    device_id,
    timestamp,
    value,
    ROUND(((value - mean_val) / NULLIF(std_val, 0))::numeric, 4) AS z_score
FROM windowed
WHERE std_val > 0
  AND ABS((value - mean_val) / std_val) >= 3.0
ORDER BY ABS((value - mean_val) / std_val) DESC, timestamp DESC
LIMIT 100;


-- =============================================================================
-- 3. Détection d'anomalies robuste par IQR (clôtures de Tukey, k = 1.5)
--    Moins sensible aux valeurs extrêmes isolées que le z-score sur séries asymétriques.
-- =============================================================================
WITH bounds AS (
    SELECT
        t.device_id,
        percentile_cont(0.25) WITHIN GROUP (ORDER BY t.voltage) AS q1,
        percentile_cont(0.75) WITHIN GROUP (ORDER BY t.voltage) AS q3
    FROM telemetries AS t
    WHERE t.voltage IS NOT NULL
      AND t.timestamp >= :from_ts
      AND t.timestamp <= :to_ts
    GROUP BY t.device_id
)
SELECT
    t.id,
    t.device_id,
    t.timestamp,
    t.voltage AS value,
    b.q1,
    b.q3,
    (b.q3 - b.q1) AS iqr,
    CASE
        WHEN t.voltage > b.q3 THEN (t.voltage - b.q3) / NULLIF(b.q3 - b.q1, 0)
        ELSE (t.voltage - b.q1) / NULLIF(b.q3 - b.q1, 0)
    END AS iqr_distance
FROM telemetries AS t
JOIN bounds AS b ON b.device_id = t.device_id
WHERE (b.q3 - b.q1) > 0
  AND (
      t.voltage < b.q1 - 1.5 * (b.q3 - b.q1)
      OR t.voltage > b.q3 + 1.5 * (b.q3 - b.q1)
  )
ORDER BY ABS(iqr_distance) DESC, t.timestamp DESC
LIMIT 100;


-- =============================================================================
-- 4. Migration manuelle idempotente d'une base existante (NE PAS exécuter à l'aveugle)
--    `Base.metadata.create_all()` ne modifie pas une table `telemetries` déjà créée.
--    Exécuter chaque étape après sauvegarde (`pg_dump`).
-- =============================================================================
/*
-- Étape 4.1 : Créer la table `devices` si absente
CREATE TABLE IF NOT EXISTS devices (
    id               VARCHAR(64)  PRIMARY KEY,
    name             VARCHAR(120) NOT NULL,
    device_type      VARCHAR(32)  NOT NULL DEFAULT 'meter'
                     CHECK (device_type IN ('meter', 'inverter', 'battery', 'simulator', 'sensor')),
    location         VARCHAR(160),
    firmware_version VARCHAR(32),
    status           VARCHAR(20)  NOT NULL DEFAULT 'active'
                     CHECK (status IN ('active', 'inactive', 'maintenance', 'fault')),
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- Étape 4.2 : Vérifier l'absence de NULL dans `device_id` et `timestamp` avant contrainte
-- SELECT COUNT(*) FROM telemetries WHERE device_id IS NULL OR timestamp IS NULL;

-- Étape 4.3 : Enregistrer les device_id historiques dans `devices` avant d'ajouter la FK
INSERT INTO devices (id, name, device_type, status)
SELECT DISTINCT t.device_id, t.device_id, 'meter', 'active'
FROM telemetries AS t
WHERE t.device_id IS NOT NULL
ON CONFLICT (id) DO NOTHING;

-- Étape 4.4 : Ajouter les nouvelles colonnes (sans réécriture de table sous PostgreSQL 11+)
ALTER TABLE telemetries
    ADD COLUMN IF NOT EXISTS soc           DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS production_kw DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS status        VARCHAR(20) NOT NULL DEFAULT 'ok',
    ADD COLUMN IF NOT EXISTS is_simulated  BOOLEAN     NOT NULL DEFAULT false;

-- Étape 4.5 : Contraintes ajoutées en `NOT VALID` pour limiter le verrou, puis validées
ALTER TABLE telemetries
    ADD CONSTRAINT fk_telemetries_device_id
        FOREIGN KEY (device_id) REFERENCES devices (id) ON DELETE RESTRICT NOT VALID;
ALTER TABLE telemetries VALIDATE CONSTRAINT fk_telemetries_device_id;

ALTER TABLE telemetries
    ADD CONSTRAINT ck_telemetries_soc_range
        CHECK (soc IS NULL OR (soc >= 0 AND soc <= 100)) NOT VALID;
ALTER TABLE telemetries VALIDATE CONSTRAINT ck_telemetries_soc_range;

ALTER TABLE telemetries
    ADD CONSTRAINT ck_telemetries_production_kw_non_negative
        CHECK (production_kw IS NULL OR production_kw >= 0) NOT VALID;
ALTER TABLE telemetries VALIDATE CONSTRAINT ck_telemetries_production_kw_non_negative;

ALTER TABLE telemetries
    ADD CONSTRAINT ck_telemetries_status
        CHECK (status IN ('ok', 'warning', 'fault', 'offline')) NOT VALID;
ALTER TABLE telemetries VALIDATE CONSTRAINT ck_telemetries_status;

-- Étape 4.6 : Index composites sans bloquer les écritures (hors transaction)
CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_telemetries_device_id_timestamp_desc
    ON telemetries (device_id, timestamp DESC);
CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_telemetries_timestamp_desc
    ON telemetries (timestamp DESC);

-- Optionnel : supprimer l'ancien index simple devenu redondant avec le préfixe gauche
-- DROP INDEX CONCURRENTLY IF EXISTS ix_telemetries_device_id;
*/
