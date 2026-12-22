"""
Configuration centralisée via Pydantic Settings v2.
Charge automatiquement depuis le fichier .env à la racine du dépôt (non committé),
avec repli sur les valeurs par défaut définies dans Settings.
"""
from pathlib import Path
from typing import Optional
from pydantic import Field, PostgresDsn, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"


class Settings(BaseSettings):
    """Configuration de l'application VoltSense Analytics."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Base de données ---
    database_url: PostgresDsn = Field(
        default="postgresql+pg8000://postgres:postgres@localhost:5432/voltsense_db",
        description="URL de connexion PostgreSQL (format SQLAlchemy)",
        validation_alias="DATABASE_URL",
    )

    # --- MQTT Broker ---
    mqtt_broker_host: str = Field(default="localhost", validation_alias="MQTT_BROKER_HOST")
    mqtt_broker_port: int = Field(default=1883, validation_alias="MQTT_BROKER_PORT")
    mqtt_username: Optional[str] = Field(default=None, validation_alias="MQTT_USERNAME")
    mqtt_password: Optional[str] = Field(default=None, validation_alias="MQTT_PASSWORD")
    mqtt_tls_enabled: bool = Field(default=False, validation_alias="MQTT_TLS_ENABLED")

    @field_validator("mqtt_username", "mqtt_password", mode="before")
    @classmethod
    def normalize_empty_mqtt_credentials(cls, value: Optional[str]) -> Optional[str]:
        """Convertit les chaînes vides issues de .env en None."""
        if isinstance(value, str) and value.strip() == "":
            return None
        return value

    @property
    def mqtt_broker_url(self) -> str:
        """URL de connexion MQTT complète."""
        scheme = "mqtts" if self.mqtt_tls_enabled else "mqtt"
        auth = ""
        if self.mqtt_username:
            auth = f"{self.mqtt_username}"
            if self.mqtt_password:
                auth += f":{self.mqtt_password}"
            auth += "@"
        return f"{scheme}://{auth}{self.mqtt_broker_host}:{self.mqtt_broker_port}"

    # --- API FastAPI ---
    api_host: str = Field(default="0.0.0.0", validation_alias="API_HOST")
    api_port: int = Field(default=8000, validation_alias="API_PORT")
    api_reload: bool = Field(default=True, validation_alias="API_RELOAD")

    # --- Simulateur ---
    simulator_device_id: str = Field(default="ESP32_SIM_001", validation_alias="SIMULATOR_DEVICE_ID")
    simulator_interval_seconds: int = Field(default=5, validation_alias="SIMULATOR_INTERVAL_SECONDS")
    simulator_mqtt_topic: str = Field(default="voltsense/telemetry", validation_alias="SIMULATOR_MQTT_TOPIC")

    # --- Logging ---
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")


# Instance unique (singleton) à importer partout
settings = Settings()


def get_database_url() -> str:
    """Retourne l'URL de base de données sous forme de string pour SQLAlchemy."""
    return str(settings.database_url)


def get_mqtt_config() -> dict:
    """Retourne la config MQTT sous forme de dict pour paho-mqtt."""
    return {
        "host": settings.mqtt_broker_host,
        "port": settings.mqtt_broker_port,
        "username": settings.mqtt_username,
        "password": settings.mqtt_password,
        "tls": settings.mqtt_tls_enabled,
    }