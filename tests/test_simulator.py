"""Tests du simulateur IoT/MQTT (sans broker ni PostgreSQL requis)."""
from __future__ import annotations

import random
from datetime import datetime, timezone

import pytest

from simulator import (
    InvalidTransitionError,
    NodeState,
    NodeStateMachine,
    TelemetryBuffer,
    build_default_profiles,
)
from backend.schemas import DeviceTelemetryCreate


class TestNodeStateMachine:
    def test_initial_state_is_reconnecting(self):
        m = NodeStateMachine("N1")
        assert m.state == NodeState.RECONNECTING

    def test_allowed_transitions(self):
        m = NodeStateMachine("N1")
        assert m.transition(NodeState.NORMAL, "start") is True
        assert m.state == NodeState.NORMAL
        assert m.transition(NodeState.DEGRADED, "issue") is True
        assert m.state == NodeState.DEGRADED
        assert m.transition(NodeState.RECONNECTING, "retry") is True
        assert m.state == NodeState.RECONNECTING

    def test_same_state_returns_false(self):
        m = NodeStateMachine("N1", state=NodeState.NORMAL)
        assert m.transition(NodeState.NORMAL, "noop") is False

    def test_offline_to_normal_forbidden(self):
        m = NodeStateMachine("N1", state=NodeState.OFFLINE)
        with pytest.raises(InvalidTransitionError):
            m.transition(NodeState.NORMAL, "direct")

    def test_history_recorded(self):
        m = NodeStateMachine("N1")
        m.transition(NodeState.NORMAL, "boot")
        assert len(m.history) == 1
        assert m.history[0].from_state == NodeState.RECONNECTING
        assert m.history[0].to_state == NodeState.NORMAL

    def test_summary(self):
        m = NodeStateMachine("N1")
        m.transition(NodeState.NORMAL, "boot")
        s = m.summary()
        assert s["node_id"] == "N1"
        assert s["state"] == "NORMAL"
        assert s["last_reason"] == "boot"


class TestTelemetryBuffer:
    def test_bounded_eviction(self):
        buf = TelemetryBuffer(max_size=3)
        for i in range(5):
            buf.push(__import__("simulator").buffer.BufferedMessage("t", "d", {"i": i}))
        assert buf.size == 3
        assert buf.dropped_count == 2

    def test_fifo_order(self):
        buf = TelemetryBuffer(max_size=10)
        msgs = [
            __import__("simulator").buffer.BufferedMessage("t", "d", {"i": i}) for i in range(4)
        ]
        for m in msgs:
            buf.push(m)
        batch = buf.pop_batch(max_items=2)
        assert [m.payload["i"] for m in batch] == [0, 1]
        assert buf.size == 2

    def test_requeue_front(self):
        buf = TelemetryBuffer(max_size=10)
        buf.push(__import__("simulator").buffer.BufferedMessage("t", "d", {"i": 1}))
        requeued = [__import__("simulator").buffer.BufferedMessage("t", "d", {"i": 0})]
        buf.requeue_front(requeued)
        batch = buf.pop_batch(max_items=5)
        assert [m.payload["i"] for m in batch] == [0, 1]


class TestDefaultProfiles:
    def test_three_nodes(self):
        profiles = build_default_profiles()
        assert len(profiles) == 3
        ids = {p.device_id for p in profiles}
        assert ids == {"ESP32_RES_001", "ESP32_PV_001", "ESP32_CRIT_001"}

    def test_payload_matches_schema(self):
        p = build_default_profiles()[0]
        payload = p.generate_payload(random.Random(42), sim_time=datetime(2026, 12, 22, 14, 0, 0, tzinfo=timezone.utc))
        # Doit être valide contre DeviceTelemetryCreate (device_id est dans l'URL, pas dans le corps)
        validated = DeviceTelemetryCreate(**payload)
        assert validated.is_simulated is True
        assert validated.timestamp.tzinfo == timezone.utc
        assert validated.voltage >= 0
        assert 45.0 <= validated.frequency <= 55.0

    def test_pv_soc_bounds(self):
        pv = build_default_profiles()[1]
        rng = random.Random(7)
        for step in range(96):
            payload = pv.generate_payload(rng, sim_time=datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc))
            if payload["soc"] is not None:
                assert 0.0 <= payload["soc"] <= 100.0
