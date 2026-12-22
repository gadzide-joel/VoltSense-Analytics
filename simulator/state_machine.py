"""
Machine à états explicite d'un nœud ESP32 simulé.

Transitions autorisées :
- NORMAL       -> DEGRADED, RECONNECTING, OFFLINE
- DEGRADED     -> NORMAL, RECONNECTING, OFFLINE
- RECONNECTING -> NORMAL, DEGRADED, OFFLINE
- OFFLINE      -> RECONNECTING, DEGRADED, OFFLINE

Le retour de OFFLINE vers NORMAL impose de passer par RECONNECTING
(pas de saut direct sans validation de reprise de connectivité).
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import logging
from typing import Optional

logger = logging.getLogger(__name__)


class NodeState(str, Enum):
    NORMAL = "NORMAL"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"
    RECONNECTING = "RECONNECTING"


ALLOWED_TRANSITIONS: dict[NodeState, frozenset[NodeState]] = {
    NodeState.NORMAL: frozenset({NodeState.DEGRADED, NodeState.RECONNECTING, NodeState.OFFLINE}),
    NodeState.DEGRADED: frozenset({NodeState.NORMAL, NodeState.RECONNECTING, NodeState.OFFLINE}),
    NodeState.RECONNECTING: frozenset({NodeState.NORMAL, NodeState.DEGRADED, NodeState.OFFLINE}),
    NodeState.OFFLINE: frozenset({NodeState.RECONNECTING, NodeState.DEGRADED, NodeState.OFFLINE}),
}


class InvalidTransitionError(ValueError):
    """Levée lors d'une transition non autorisée par la machine à états."""


@dataclass
class StateTransition:
    from_state: NodeState
    to_state: NodeState
    reason: str
    at: datetime


@dataclass
class NodeStateMachine:
    node_id: str
    state: NodeState = NodeState.RECONNECTING
    entered_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    last_reason: str = "initialisation"
    history: list[StateTransition] = field(default_factory=list)
    max_history: int = 50

    def transition(self, target: NodeState, reason: str = "") -> bool:
        """
        Applique une transition vers `target`.
        Retourne True si l'état a effectivement changé, False si déjà dans `target`.
        """
        if target == self.state:
            return False

        if target not in ALLOWED_TRANSITIONS[self.state]:
            raise InvalidTransitionError(
                f"[{self.node_id}] Transition interdite : {self.state.value} -> {target.value} ({reason})"
            )

        now = datetime.now(timezone.utc)
        previous = self.state
        self.state = target
        self.entered_at = now
        self.last_reason = reason or "transition"

        record = StateTransition(
            from_state=previous,
            to_state=target,
            reason=self.last_reason,
            at=now,
        )
        self.history.append(record)
        if len(self.history) > self.max_history:
            self.history.pop(0)

        logger.info(
            "[%s] État %s -> %s (%s)",
            self.node_id,
            previous.value,
            target.value,
            self.last_reason,
        )
        return True

    def can_transition_to(self, target: NodeState) -> bool:
        return target == self.state or target in ALLOWED_TRANSITIONS[self.state]

    def summary(self) -> dict[str, Optional[str]]:
        return {
            "node_id": self.node_id,
            "state": self.state.value,
            "entered_at": self.entered_at.isoformat().replace("+00:00", "Z"),
            "last_reason": self.last_reason,
        }
