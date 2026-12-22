"""Entree CLI : python -m simulator [--iterations N] [--interval S] [--no-mqtt]"""
from __future__ import annotations

import argparse
import logging
import sys

from .runner import SimulatorRunner


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="simulator", description="Simulateur IoT/MQTT VoltSense Analytics")
    parser.add_argument("--iterations", type=int, default=None, help="Nombre d'iterations puis arret (dry-run).")
    parser.add_argument("--interval", type=float, default=5.0, help="Intervalle entre releves (secondes).")
    parser.add_argument("--no-mqtt", action="store_true", help="Desactiver MQTT (fallback HTTP uniquement).")
    parser.add_argument("--no-http", action="store_true", help="Desactiver le fallback HTTP.")
    parser.add_argument("--mqtt-host", default="localhost")
    parser.add_argument("--mqtt-port", type=int, default=1883)
    parser.add_argument("--api-base", default="http://127.0.0.1:8000")
    parser.add_argument("--buffer-size", type=int, default=500)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    runner = SimulatorRunner(
        interval_seconds=args.interval,
        mqtt_host=args.mqtt_host,
        mqtt_port=args.mqtt_port,
        api_base_url=args.api_base,
        buffer_max_size=args.buffer_size,
        enable_mqtt=not args.no_mqtt,
        enable_http_fallback=not args.no_http,
    )
    try:
        runner.start(max_iterations=args.iterations)
    except KeyboardInterrupt:
        runner.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
