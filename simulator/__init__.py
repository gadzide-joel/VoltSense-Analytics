"""Simulateur IoT/MQTT multi-nœuds ESP32 pour VoltSense Analytics (données simulées)."""
from .buffer import BufferedMessage, TelemetryBuffer
from .http_client import HttpFallback, HttpPublishResult
from .mqtt_client import MqttPublisher, MqttPublishResult
from .mqtt_bridge import MqttBridge
from .profiles import NodeProfile, build_default_profiles
from .runner import SimulatorRunner
from .state_machine import InvalidTransitionError, NodeState, NodeStateMachine

__all__ = [
    "BufferedMessage",
    "HttpFallback",
    "HttpPublishResult",
    "InvalidTransitionError",
    "MqttBridge",
    "MqttPublishResult",
    "MqttPublisher",
    "NodeProfile",
    "NodeState",
    "NodeStateMachine",
    "SimulatorRunner",
    "TelemetryBuffer",
    "build_default_profiles",
]
