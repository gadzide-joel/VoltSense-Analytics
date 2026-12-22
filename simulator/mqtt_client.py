"""
Client MQTT dédié à la publication des télémesures simulées (QoS 1 + LWT).
Compatible paho-mqtt 2.x.
"""
from __future__ import annotations

import json
import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Optional

try:
    from paho.mqtt import client as mqtt_client
except ImportError:  # pragma: no cover - paho-mqtt requis pour ce module
    mqtt_client = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


@dataclass
class MqttPublishResult:
    success: bool
    mid: Optional[int]
    reason_code: Optional[int] = None


class MqttPublisher:
    """Publicateur MQTT avec Last Will and Testament, QoS 1, reconnexion et backoff exponentiel."""

    def __init__(
        self,
        host: str,
        port: int = 1883,
        client_id: str = "voltsense-simulator",
        keepalive: int = 30,
        username: Optional[str] = None,
        password: Optional[str] = None,
        tls: bool = False,
        lwt_topic: str = "voltsense/system/status",
        qos: int = 1,
        min_backoff: float = 1.0,
        max_backoff: float = 60.0,
    ) -> None:
        if mqtt_client is None:
            raise ImportError("paho-mqtt n'est pas installé ; impossible d'utiliser MqttPublisher.")
        self._host = host
        self._port = port
        self._keepalive = keepalive
        self._qos = qos
        self._min_backoff = min_backoff
        self._max_backoff = max_backoff
        self._client = mqtt_client.Client(
            callback_api_version=mqtt_client.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            clean_session=False,
        )
        if username:
            self._client.username_pw_set(username, password or None)
        if tls:
            self._client.tls_set()
        # LWT : le broker publie ce message si la connexion est coupée brutalement.
        self._client.will_set(
            lwt_topic,
            json.dumps({"status": "offline", "at": _utc_now()}),
            qos=qos,
            retain=False,
        )
        self._connected = False
        self._loop_started = False
        self._connect_attempts = 0
        self._on_state_change: Optional[Callable[[bool], None]] = None

    @property
    def is_connected(self) -> bool:
        return self._connected

    def set_state_listener(self, callback: Callable[[bool], None]) -> None:
        self._on_state_change = callback

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        self._connected = reason_code == 0
        self._connect_attempts = 0
        if self._connected:
            logger.info("MQTT connecté à %s:%s (rc=%s)", self._host, self._port, reason_code)
            # Annonce en ligne propre ; le LWT n'est envoyé qu'en cas de déconnexion anormale.
            cid = self._client._client_id
            cid = cid.decode() if isinstance(cid, bytes) else str(cid)
            self.publish_raw(
                "voltsense/system/status",
                {"status": "online", "client_id": cid, "at": _utc_now()},
                qos=self._qos,
            )
        else:
            logger.warning("Échec de connexion MQTT (rc=%s)", reason_code)
        if self._on_state_change:
            try:
                self._on_state_change(self._connected)
            except Exception:  # pragma: no cover
                logger.exception("Erreur dans le listener d'état MQTT")

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties) -> None:
        self._connected = False
        logger.warning("MQTT déconnecté (rc=%s)", reason_code)
        if self._on_state_change:
            try:
                self._on_state_change(False)
            except Exception:  # pragma: no cover
                logger.exception("Erreur dans le listener d'état MQTT")

    def _on_publish(self, client, userdata, mid, reason_code, properties) -> None:
        # Accusé de réception QoS 1 géré implicitement par paho-mqtt.
        pass

    def connect(self, blocking_timeout: float = 5.0) -> bool:
        """Tente une connexion et attend le CONNACK pendant `blocking_timeout`."""
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_publish = self._on_publish
        try:
            self._client.connect(self._host, self._port, keepalive=self._keepalive)
        except OSError as exc:
            logger.error("Impossible d'atteindre le broker MQTT %s:%s : %s", self._host, self._port, exc)
            self._connected = False
            if self._on_state_change:
                self._on_state_change(False)
            return False
        if not self._loop_started:
            self._client.loop_start()
            self._loop_started = True
        deadline = time.time() + blocking_timeout
        while not self._connected and time.time() < deadline:
            time.sleep(0.1)
        return self._connected

    def reconnect_with_backoff(self) -> bool:
        """Tentative de reconnexion avec backoff exponentiel + jitter."""
        self._connect_attempts += 1
        delay = min(self._min_backoff * (2 ** (self._connect_attempts - 1)), self._max_backoff)
        delay += random.uniform(0, min(1.0, delay * 0.1))  # jitter
        logger.info("Reconnexion MQTT dans %.1fs (tentative %s)", delay, self._connect_attempts)
        time.sleep(delay)
        return self.connect(blocking_timeout=5.0)

    def publish(self, topic: str, payload: dict[str, Any]) -> MqttPublishResult:
        """Publie un dictionnaire sérialisé en JSON avec QoS 1."""
        if not self._connected:
            return MqttPublishResult(success=False, mid=None, reason_code=None)
        text = json.dumps(payload, separators=(",", ":"))
        try:
            result = self._client.publish(topic, text, qos=self._qos)
            mid = getattr(result, "mid", None)
            rc = getattr(result, "rc", None)
            return MqttPublishResult(success=(rc == 0), mid=mid, reason_code=rc)
        except Exception:  # pragma: no cover - réseau
            logger.exception("Erreur lors de la publication MQTT sur %s", topic)
            self._connected = False
            if self._on_state_change:
                self._on_state_change(False)
            return MqttPublishResult(success=False, mid=None, reason_code=None)

    def publish_raw(self, topic: str, payload: Any, qos: Optional[int] = None) -> None:
        """Publication brute (usage interne : statut en ligne/hors-ligne)."""
        if not self._connected:
            return
        try:
            body = payload if isinstance(payload, str) else json.dumps(payload)
            self._client.publish(topic, body, qos=qos or self._qos)
        except Exception:  # pragma: no cover
            logger.exception("Erreur publication brute MQTT %s", topic)

    def close(self) -> None:
        """Déconnexion propre : le broker ne déclenche pas le LWT."""
        try:
            self._client.disconnect()
        except Exception:  # pragma: no cover
            pass
        try:
            if self._loop_started:
                self._client.loop_stop()
        except Exception:  # pragma: no cover
            pass
        self._connected = False
        self._loop_started = False


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
