#!/usr/bin/env python3
"""Headless background daemon for Acer ALG AL15G-53 Control Center.

Restores saved profile on login and maintains custom fan curves when enabled.
"""

from __future__ import annotations

import signal
import sys
import time

from alg_backend import AcerAlgBackend, AppConfig

RUNNING = True


def _stop(_sig: int, _frame: object) -> None:
    global RUNNING
    RUNNING = False


def main() -> int:
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    backend = AcerAlgBackend()
    for _ in range(15):
        if backend.is_driver_loaded():
            break
        time.sleep(1)

    if not backend.is_driver_loaded():
        print("acer_alg_ec driver not loaded; exiting.", file=sys.stderr)
        return 1

    cfg = AppConfig.load()
    if cfg.restore_on_start:
        backend.set_power_mode(cfg.power_mode)
        backend.set_kbd_brightness(cfg.kbd_brightness)
        if cfg.kbd_effect_mode == "static":
            backend.set_kbd_color(*cfg.kbd_color)
        elif cfg.kbd_effect_mode.startswith("hw_"):
            backend.set_kbd_hw_effect(int(cfg.kbd_effect_mode.split("_")[1]))
        backend.set_battery_limit(cfg.bat_limit_enabled, cfg.bat_start, cfg.bat_stop)

    while RUNNING:
        cfg = AppConfig.load()
        if cfg.fan_mode == "curve":
            t = backend.read_telemetry(poll_nvidia=False)
            target = backend.interpolate_curve(max(t.cpu_temp, t.gpu_temp), cfg.curve_points)
            backend.set_fan_duty(target, target)
        time.sleep(2)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
