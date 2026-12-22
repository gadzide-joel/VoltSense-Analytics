"""
Profils de charge et de production sur 24h pour un mini-réseau hybride.

AVERTISSEMENT : Toutes les séries générées par ce module sont des DONNÉES SIMULÉES
à des fins de développement, de démonstration et de test d'intégration. Elles ne
remplacent pas des mesures réelles de capteurs électriques.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
import random
from typing import Any, Literal, Optional

ProfileKind = Literal["residential", "solar_pv", "critical_load"]


@dataclass
class NodeProfile:
    """Paramètres d'un nœud ESP32 simulé."""

    device_id: str
    name: str
    device_type: Literal["meter", "inverter", "battery", "simulator", "sensor"]
    profile_kind: ProfileKind
    location: str
    firmware_version: str = "1.4.0-sim"
    nominal_voltage: float = 230.0
    nominal_frequency: float = 50.0
    power_factor: float = 0.95
    peak_power_w: float = 1800.0
    base_power_w: float = 300.0
    pv_peak_kw: float = 0.0
    battery_capacity_kwh: float = 0.0
    initial_soc: Optional[float] = None
    _soc: Optional[float] = field(default=None, init=False, repr=False)
    _cloud_factor: float = field(default=1.0, init=False, repr=False)
    _tick_count: int = field(default=0, init=False, repr=False)

    def __post_init__(self) -> None:
        self._soc = self.initial_soc

    def device_registration(self) -> dict[str, Any]:
        """Payload compatible avec `backend.schemas.DeviceCreate`."""
        return {
            "id": self.device_id,
            "name": self.name,
            "device_type": self.device_type,
            "location": self.location,
            "firmware_version": self.firmware_version,
            "status": "active",
        }

    def generate_payload(
        self,
        rng: random.Random,
        sim_time: Optional[datetime] = None,
        dt_seconds: float = 5.0,
    ) -> dict[str, Any]:
        """
        Génère un relevé simulé compatible avec `backend.schemas.DeviceTelemetryCreate`.
        `is_simulated` est forcé à True pour empêcher toute confusion avec le réel.
        """
        ts = (sim_time or datetime.now(timezone.utc)).astimezone(timezone.utc)
        hour = ts.hour + ts.minute / 60.0 + ts.second / 3600.0
        dt_hours = max(dt_seconds, 0.0) / 3600.0
        self._tick_count += 1

        if self.profile_kind == "residential":
            power_w, production_kw, soc = self._residential_step(hour, rng)
        elif self.profile_kind == "solar_pv":
            power_w, production_kw, soc = self._solar_pv_step(hour, dt_hours, rng)
        else:
            power_w, production_kw, soc = self._critical_load_step(hour, rng)

        # Légère chute de tension ohmique corrélée à la puissance + bruit réseau.
        load_ratio = min(power_w / max(self.peak_power_w, 1.0), 1.5)
        voltage = self.nominal_voltage - 4.5 * load_ratio + rng.gauss(0.0, 1.8)
        # Micro-creux de tension rare (~1 % des ticks) pour tester les alertes.
        if rng.random() < 0.01:
            voltage -= rng.uniform(14.0, 26.0)
        voltage = max(0.0, round(voltage, 2))

        current = round(power_w / max(voltage * self.power_factor, 1.0), 3)
        frequency = round(max(45.0, min(55.0, self.nominal_frequency + rng.gauss(0.0, 0.06))), 3)

        # Courbe de température ambiante (min ~24 °C vers 05h, max ~34 °C vers 15h) + échauffement interne.
        ambient = 29.0 + 5.0 * math.sin(2.0 * math.pi * (hour - 9.0) / 24.0)
        self_heating = 2.8 * load_ratio + (1.5 * (production_kw or 0.0) if production_kw else 0.0)
        temperature = round(ambient + self_heating + rng.gauss(0.0, 0.4), 2)

        status = _derive_status(voltage=voltage, frequency=frequency, temperature=temperature, soc=soc)

        return {
            "voltage": voltage,
            "current": current,
            "power": round(max(0.0, power_w), 2),
            "frequency": frequency,
            "temperature": temperature,
            "soc": round(soc, 2) if soc is not None else None,
            "production_kw": round(production_kw, 3) if production_kw is not None else None,
            "status": status,
            "is_simulated": True,
            "timestamp": ts.isoformat().replace("+00:00", "Z"),
        }

    def _residential_step(self, hour: float, rng: random.Random) -> tuple[float, None, None]:
        morning_peak = math.exp(-((hour - 7.5) ** 2) / 2.2)
        evening_peak = math.exp(-((hour - 20.0) ** 2) / 4.0)
        midday_base = 0.25 * math.exp(-((hour - 13.0) ** 2) / 6.0)
        normalized = min(1.15, 0.65 * morning_peak + 1.0 * evening_peak + midday_base)
        power_w = self.base_power_w + (self.peak_power_w - self.base_power_w) * normalized
        power_w += rng.gauss(0.0, 45.0)
        return max(80.0, power_w), None, None

    def _solar_pv_step(
        self,
        hour: float,
        dt_hours: float,
        rng: random.Random,
    ) -> tuple[float, float, Optional[float]]:
        # Fenêtre solaire 06:00 -> 18:30 (demi-sinusoïde) modulée par un facteur nuageux AR(1).
        if 6.0 <= hour <= 18.5:
            solar_phase = (hour - 6.0) / 12.5
            clear_sky = math.sin(math.pi * solar_phase) ** 1.3
            # Processus AR(1) borné simulant le passage progressif de nuages.
            self._cloud_factor = 0.85 * self._cloud_factor + 0.15 * rng.uniform(0.35, 1.05)
            self._cloud_factor = max(0.25, min(1.0, self._cloud_factor))
            production_kw = max(0.0, self.pv_peak_kw * clear_sky * self._cloud_factor + rng.gauss(0.0, 0.03))
        else:
            # Légère dissipation nocturne / convergence ciel dégagé pour le lendemain.
            self._cloud_factor = 0.9 * self._cloud_factor + 0.1 * 0.95
            production_kw = 0.0

        # Autoconsommation locale de l'onduleur hybride (~450 à 750 W selon l'heure).
        local_demand_w = self.base_power_w + 220.0 * math.exp(-((hour - 19.5) ** 2) / 8.0) + rng.gauss(0.0, 20.0)
        local_demand_w = max(150.0, local_demand_w)
        net_kw = production_kw - (local_demand_w / 1000.0)

        if self._soc is not None and self.battery_capacity_kwh > 0.0:
            efficiency = 0.92 if net_kw >= 0 else 1.0 / 0.92
            delta_soc = (net_kw * dt_hours * efficiency / self.battery_capacity_kwh) * 100.0
            self._soc = max(10.0, min(100.0, self._soc + delta_soc))

        # `power` représente le flux actif instantané délivré côté AC (>= 0).
        delivered_w = max(local_demand_w, production_kw * 1000.0)
        return delivered_w, production_kw, self._soc

    def _critical_load_step(self, hour: float, rng: random.Random) -> tuple[float, None, None]:
        # Charge critique stable avec cycle compresseur (~120 W toutes les ~12 mesures).
        duty_cycle = 120.0 if (self._tick_count % 12) < 5 else 0.0
        # Légère hausse diurne liée au refroidissement.
        thermal_extra = 60.0 * max(0.0, math.sin(2.0 * math.pi * (hour - 8.0) / 24.0))
        power_w = self.base_power_w + duty_cycle + thermal_extra + rng.gauss(0.0, 12.0)
        return max(200.0, power_w), None, None


def _derive_status(
    voltage: float,
    frequency: float,
    temperature: float,
    soc: Optional[float],
) -> Literal["ok", "warning", "fault", "offline"]:
    if voltage < 195.0 or voltage > 255.0 or abs(frequency - 50.0) > 1.0 or temperature > 55.0:
        return "fault"
    if (
        voltage < 212.0
        or voltage > 246.0
        or abs(frequency - 50.0) > 0.4
        or temperature > 42.0
        or (soc is not None and soc < 22.0)
    ):
        return "warning"
    return "ok"


def build_default_profiles() -> list[NodeProfile]:
    """Construit les 3 nœuds simulés représentatifs d'un mini-réseau hybride."""
    return [
        NodeProfile(
            device_id="ESP32_RES_001",
            name="Compteur résidentiel (simulé)",
            device_type="meter",
            profile_kind="residential",
            location="Tableau domestique - Secteur A",
            power_factor=0.93,
            base_power_w=310.0,
            peak_power_w=1750.0,
        ),
        NodeProfile(
            device_id="ESP32_PV_001",
            name="Onduleur solaire hybride PV+Batterie (simulé)",
            device_type="inverter",
            profile_kind="solar_pv",
            location="Local technique - Toiture PV",
            power_factor=0.99,
            base_power_w=420.0,
            peak_power_w=3200.0,
            pv_peak_kw=3.2,
            battery_capacity_kwh=5.0,
            initial_soc=62.0,
        ),
        NodeProfile(
            device_id="ESP32_CRIT_001",
            name="Charge prioritaire critique (simulée)",
            device_type="sensor",
            profile_kind="critical_load",
            location="Local froid / Télécoms",
            power_factor=0.90,
            base_power_w=480.0,
            peak_power_w=900.0,
        ),
    ]
