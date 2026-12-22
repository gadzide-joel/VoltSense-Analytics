"""
Orchestre le simulateur multi-nœuds : génération de profils, publication MQTT
avec fallback HTTP, machine à états par nœud et arrêt propre sur SIGINT/SIGTERM.
"""
from __future__ import annotations

import logging
import random
import signal
import threading
import time
from datetime import datetime, timezone
from typing import Callable, Optional

from .buffer import BufferedMessage, TelemetryBuffer
from .http_client import HttpFallback, HttpPublishResult
from .mqtt_client import MqttPublisher, MqttPublishResult
from .profiles import NodeProfile, build_default_profiles
from .state_machine import NodeState, NodeStateMachine

logger = logging.getLogger(__name__)


class SimulatorRunner:
    def __init__(
        self,
        profiles: Optional[list[NodeProfile]] = None,
        mqtt_host: str = "localhost",
        mqtt_port: int = 1883,
        mqtt_client_id: str = "voltsense-simulator",
        api_base_url: str = "http://127.0.0.1:8000",
        interval_seconds: float = 5.0,
        buffer_max_size: int = 500,
        mqtt_qos: int = 1,
        enable_mqtt: bool = True,
        enable_http_fallback: bool = True,
        on_state_change: Optional[Callable[[str, NodeState], None]] = None,
    ) -> None:
        self._profiles = profiles or build_default_profiles()
        self._interval = interval_seconds
        self._enable_mqtt = enable_mqtt
        self._enable_http_fallback = enable_http_fallback
        self._on_state_change = on_state_change

        self._rngs = {p.device_id: random.Random(hash(p.device_id) & 0xFFFFFFFF) for p in self._profiles}
        self._states = {p.device_id: NodeStateMachine(p.device_id) for p in self._profiles}
        self._buffer = TelemetryBuffer(max_size=buffer_max_size)

        self._mqtt: Optional[MqttPublisher] = None
        if enable_mqtt:
            self._mqtt = MqttPublisher(
                host=mqtt_host,
                port=mqtt_port,
                client_id=mqtt_client_id,
                qos=mqtt_qos,
            )
            self._mqtt.set_state_listener(self._on_mqtt_state)

        self._http: Optional[HttpFallback] = HttpFallback(base_url=api_base_url) if enable_http_fallback else None

        self._running = False
        self._stop_event = threading.Event()

        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

    # ------------------------------------------------------------------ signaux
    def _signal_handler(self, signum, frame) -> None:
        logger.info("Signal %s reçu : arrêt propre demandé.", signum)
        self.stop()

    def _on_mqtt_state(self, connected: bool) -> None:
        for state in self._states.values():
            if connected and state.state == NodeState.OFFLINE:
                state.transition(NodeState.RECONNECTING, "mqtt broker de retour")
            elif not connected and state.state == NodeState.NORMAL:
                state.transition(NodeState.DEGRADED, "mqtt broker indisponible")
        if self._on_state_change:
            for device_id, state in self._states.items():
                self._on_state_change(device_id, state.state)

    # ---------------------------------------------------------------- cycle
    def start(self, max_iterations: Optional[int] = None) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event.clear()

        if self._mqtt:
            self._mqtt.connect(blocking_timeout=3.0)

        iteration = 0
        try:
            while self._running and (max_iterations is None or iteration < max_iterations):
                iteration += 1
                now = datetime.now(timezone.utc)
                self._tick(now)
                self._stop_event.wait(self._interval)
        finally:
            self._shutdown()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()

    def _shutdown(self) -> None:
        for state in self._states.values():
            if state.state != NodeState.OFFLINE:
                state.transition(NodeState.OFFLINE, "arret propre du simulateur")
        if self._mqtt:
            try:
                self._mqtt.publish_raw(
                    "voltsense/system/status", {"status": "offline", "at": _utc_now()}, qos=1
                )
            except Exception:  # pragma: no cover
                pass
            self._mqtt.close()
        if self._http:
            self._http.close()
        logger.info(
            "Simulateur arrete proprement. Messages perdus (buffer) : %s", self._buffer.dropped_count
        )

    def _tick(self, now: datetime) -> None:
        for profile in self._profiles:
            device_id = profile.device_id
            state = self._states[device_id]
            payload = profile.generate_payload(self._rngs[device_id], sim_time=now, dt_seconds=self._interval)

            topic = f"voltsense/devices/{device_id}/telemetry"
            buffered = BufferedMessage(topic=topic, device_id=device_id, payload=payload)

            sent = self._try_send(profile, device_id, payload, buffered)
            self._update_state(device_id, state, sent)

            if not sent:
                self._buffer.push(buffered)

        self._flush_buffer()

    def _try_send(
        self,
        profile: NodeProfile,
        device_id: str,
        payload: dict,
        buffered: BufferedMessage,
    ) -> bool:
        # 1. MQTT prioritaire si connecte.
        if self._mqtt and self._mqtt.is_connected:
            result: MqttPublishResult = self._mqtt.publish(buffered.topic, buffered.payload)
            if result.success:
                return True
            logger.warning("Echec publication MQTT %s (rc=%s)", device_id, result.reason_code)
        # 2. Fallback HTTP immediat.
        if self._http:
            result: HttpPublishResult = self._http.publish_telemetry(
                device_id,
                buffered.payload,
                auto_register=profile.device_registration(),
            )
            if result.success:
                return True
            logger.warning("Echec fallback HTTP %s : %s", device_id, result.detail)
        return False

    def _update_state(self, device_id: str, state: NodeStateMachine, sent: bool) -> None:
        if sent:
            if state.state in (NodeState.DEGRADED, NodeState.RECONNECTING):
                state.transition(NodeState.NORMAL, "envoi retabli")
            elif state.state != NodeState.NORMAL:
                state.transition(NodeState.NORMAL, "envoi reussi")
        else:
            if state.state == NodeState.NORMAL:
                state.transition(NodeState.DEGRADED, "premier echec d'envoi")
            elif state.state == NodeState.DEGRADED and self._buffer.size > self._buffer.max_size * 0.8:
                state.transition(NodeState.OFFLINE, "buffer quasi sature")
        if self._on_state_change:
            self._on_state_change(device_id, state.state)

    def _flush_buffer(self) -> None:
        if self._buffer.size == 0:
            return
        batch = self._buffer.pop_batch(max_items=20)
        requeue: list[BufferedMessage] = []
        for msg in batch:
            ok = False
            if self._mqtt and self._mqtt.is_connected:
                r = self._mqtt.publish(msg.topic, msg.payload)
                ok = r.success
            if not ok and self._http:
                r = self._http.publish_telemetry(msg.device_id, msg.payload)
                ok = r.success
            if ok:
                continue
            requeue.append(msg)
        if requeue:
            self._buffer.requeue_front(requeue)

    # ---------------------------------------------------------------- etat
    def states(self) -> dict[str, dict]:
        return {device_id: state.summary() for device_id, state in self._states.items()}

    def buffer_stats(self) -> dict[str, int]:
        return {
            "size": self._buffer.size,
            "max_size": self._buffer.max_size,
            "dropped": self._buffer.dropped_count,
        }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
