"""
Buffer mémoire borné (FIFO) pour absorber les coupures temporaires du broker et de l'API.

Limite connue : le stockage reste exclusivement en mémoire vive. Un crash brutal
du processus (SIGKILL / coupure secteur) entraîne la perte des messages non purgés.
"""
from collections import deque
from dataclasses import dataclass
import threading
from typing import Any


@dataclass(frozen=True)
class BufferedMessage:
    topic: str
    device_id: str
    payload: dict[str, Any]


class TelemetryBuffer:
    """File FIFO thread-safe avec éviction des messages les plus anciens si pleine."""

    def __init__(self, max_size: int = 500) -> None:
        if max_size < 1:
            raise ValueError("max_size doit être >= 1.")
        self._max_size = max_size
        self._items: deque[BufferedMessage] = deque(maxlen=max_size)
        self._dropped_count = 0
        self._lock = threading.Lock()

    def push(self, message: BufferedMessage) -> bool:
        """Ajoute un message. Retourne False si un message ancien a dû être évincé."""
        with self._lock:
            evicted = len(self._items) >= self._max_size
            if evicted:
                self._dropped_count += 1
            self._items.append(message)
            return not evicted

    def pop_batch(self, max_items: int = 20) -> list[BufferedMessage]:
        """Extrait jusqu'à `max_items` messages les plus anciens (ordre FIFO)."""
        if max_items < 1:
            return []
        batch: list[BufferedMessage] = []
        with self._lock:
            for _ in range(min(max_items, len(self._items))):
                batch.append(self._items.popleft())
        return batch

    def requeue_front(self, messages: list[BufferedMessage]) -> None:
        """Replace en tête les messages dont la réémission a échoué."""
        if not messages:
            return
        with self._lock:
            for msg in reversed(messages):
                if len(self._items) >= self._max_size:
                    # Privilégie la conservation des mesures récentes lorsque saturé.
                    self._dropped_count += 1
                    continue
                self._items.appendleft(msg)

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._items)

    @property
    def max_size(self) -> int:
        return self._max_size

    @property
    def dropped_count(self) -> int:
        with self._lock:
            return self._dropped_count

    @property
    def is_full(self) -> bool:
        with self._lock:
            return len(self._items) >= self._max_size
