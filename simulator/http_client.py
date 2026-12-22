"""
Client HTTP de fallback vers l'API FastAPI VoltSense.
Enregistre l'équipement s'il est absent (POST /api/v1/devices) puis publie
la télémesure sur POST /api/v1/devices/{id}/telemetry.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)


@dataclass
class HttpPublishResult:
    success: bool
    status_code: Optional[int]
    detail: str


class HttpFallback:
    def __init__(self, base_url: str = "http://127.0.0.1:8000", timeout: float = 3.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._session = requests.Session()
        self._session.headers.update({"Content-Type": "application/json"})
        self._registered: set[str] = set()

    def register_device(self, device: dict[str, Any]) -> bool:
        url = f"{self._base_url}/api/v1/devices"
        try:
            resp = self._session.post(url, json=device, timeout=self._timeout)
            if resp.status_code in (200, 201):
                self._registered.add(device["id"])
                logger.info("Équipement enregistré via HTTP : %s", device["id"])
                return True
            if resp.status_code == 409:
                self._registered.add(device["id"])
                return True
            logger.warning("Échec enregistrement HTTP %s (HTTP %s)", device["id"], resp.status_code)
            return False
        except requests.RequestException as exc:
            logger.warning("Indisponibilité API HTTP pour enregistrement %s : %s", device["id"], exc)
            return False

    def publish_telemetry(
        self,
        device_id: str,
        payload: dict[str, Any],
        auto_register: Optional[dict[str, Any]] = None,
    ) -> HttpPublishResult:
        url = f"{self._base_url}/api/v1/devices/{device_id}/telemetry"
        try:
            resp = self._session.post(url, json=payload, timeout=self._timeout)
            if resp.status_code in (200, 201):
                return HttpPublishResult(True, resp.status_code, "ok")
            if resp.status_code == 404 and auto_register is not None:
                # L'équipement n'existe pas : l'enregistrer puis retry une fois.
                if self.register_device(auto_register):
                    resp2 = self._session.post(url, json=payload, timeout=self._timeout)
                    if resp2.status_code in (200, 201):
                        return HttpPublishResult(True, resp2.status_code, "ok-after-register")
                    return HttpPublishResult(False, resp2.status_code, f"retry failed: {resp2.text[:200]}")
                return HttpPublishResult(False, 404, "device not found and registration failed")
            return HttpPublishResult(False, resp.status_code, resp.text[:200])
        except requests.RequestException as exc:
            logger.warning("Indisponibilité API HTTP pour %s : %s", device_id, exc)
            return HttpPublishResult(False, None, str(exc))

    def close(self) -> None:
        self._session.close()
