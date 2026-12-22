"""
Pont MQTT -> API HTTP optionnel.

Abonne aux topics `voltsense/devices/+/telemetry` et forward chaque message
vers POST /api/v1/devices/{id}/telemetry. Conçu pour etre importable sans
broker actif : la connexion MQTT n'est etablie que dans run()/start().
"""
from __future__ import annotations

import json
import logging
import re
import signal
import threading
from typing import Optional

import requests

try:
    from paho.mqtt import client as mqtt_client
except ImportError:  # pragma: no cover - paho-mqtt requis pour ce module
    mqtt_client = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

TOPIC_RE = re.compile(r"^voltsense/devices/(?P<device_id>[^/]+)/telemetry$")


class MqttBridge:
    def __init__(
        self,
        mqtt_host: str = "localhost",
        mqtt_port: int = 1883,
        api_base_url: str = "http://127.0.0.1:8000",
        client_id: str = "voltsense-mqtt-bridge",
        qos: int = 1,
        request_timeout: float = 5.0,
    ) -> None:
        self._mqtt_host = mqtt_host
        self._mqtt_port = mqtt_port
        self._api_base_url = api_base_url.rstrip("/")
        self._client_id = client_id
        self._qos = qos
        self._request_timeout = request_timeout
        self._session = requests.Session()
        self._session.headers.update({"Content-Type": "application/json"})
        self._client: Optional[mqtt_client.Client] = None  # type: ignore[assignment]
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

    def _signal_handler(self, signum, frame) -> None:
        logger.info("Signal %s recu : arret du pont MQTT.", signum)
        self.stop()

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code == 0:
            client.subscribe("voltsense/devices/+/telemetry", qos=self._qos)
            logger.info("Bridge abonne a voltsense/devices/+/telemetry")
        else:
            logger.error("Echec de connexion MQTT bridge (rc=%s)", reason_code)

    def _on_message(self, client, userdata, msg) -> None:
        match = TOPIC_RE.match(msg.topic)
        if not match:
            return
        device_id = match.group("device_id")
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.error("Message MQTT illisible sur %s : %s", msg.topic, exc)
            return
        url = f"{self._api_base_url}/api/v1/devices/{device_id}/telemetry"
        try:
            resp = self._session.post(url, json=payload, timeout=self._request_timeout)
            if resp.status_code in (200, 201):
                logger.debug("Telemetry forward %s -> HTTP %s", device_id, resp.status_code)
            elif resp.status_code == 404:
                # Equipement inconnu : enregistrement minimal puis retry.
                reg = self._session.post(
                    f"{self._api_base_url}/api/v1/devices",
                    json={
                        "id": device_id,
                        "name": device_id,
                        "device_type": "meter",
                        "location": "inconnu",
                        "firmware_version": "inconnu",
                        "status": "active",
                    },
                    timeout=self._request_timeout,
                )
                if reg.status_code in (200, 201, 409):
                    resp2 = self._session.post(url, json=payload, timeout=self._request_timeout)
                    logger.info(
                        "Telemetry forward apres enregistrement %s -> HTTP %s", device_id, resp2.status_code
                    )
                else:
                    logger.error("Echec enregistrement equipement %s (HTTP %s)", device_id, reg.status_code)
            else:
                logger.error("Echec forward %s (HTTP %s): %s", device_id, resp.status_code, resp.text[:200])
        except requests.RequestException as exc:
            logger.error("Indisponibilite API HTTP pour forward %s : %s", device_id, exc)

    def start(self, blocking_timeout: float = 5.0) -> None:
        if mqtt_client is None:
            raise ImportError("paho-mqtt n'est pas installe.")
        self._client = mqtt_client.Client(
            callback_api_version=mqtt_client.CallbackAPIVersion.VERSION2,
            client_id=self._client_id,
            clean_session=False,
        )
        self._client.on_connect = self._on_connect
        self._client.on_message = self._on_message
        try:
            self._client.connect(self._mqtt_host, self._mqtt_port, keepalive=30)
        except OSError as exc:
            logger.error(
                "Impossible d'atteindre le broker MQTT %s:%s : %s", self._mqtt_host, self._mqtt_port, exc
            )
            raise
        self._client.loop_start()
        self._running = True
        self._thread = threading.Thread(target=self._wait_stop, daemon=True)
        self._thread.start()

    def _wait_stop(self) -> None:
        self._stop_event.wait()
        self.stop()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        if self._client:
            try:
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:  # pragma: no cover
                pass

    def run_forever(self) -> None:
        self.start()
        try:
            while self._running:
                self._stop_event.wait(1.0)
        finally:
            self.stop()


def main() -> None:
    import logging as _logging

    _logging.basicConfig(level=_logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    bridge = MqttBridge()
    try:
        bridge.run_forever()
    except KeyboardInterrupt:
        bridge.stop()


if __name__ == "__main__":
    main()
