#!/usr/bin/env python3
"""Headless background daemon for Acer ALG AL15G-53 Control Center.

Restores saved profile on login, maintains custom fan curves, and syncs
Antigravity IDE / VS Code / GTK / Keyboard RGB to Caelestia's theme.
"""

from __future__ import annotations

import signal
import sys
import time

from alg_backend import AcerAlgBackend, AppConfig
from alg_music_theme import CAELESTIA_SCHEME, load_caelestia_colours, sync_apps_to_caelestia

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

    last_scheme_mtime = 0.0
    while RUNNING:
        cfg = AppConfig.load()
        if cfg.fan_mode == "curve":
            t = backend.read_telemetry(poll_nvidia=False)
            target = backend.interpolate_curve(max(t.cpu_temp, t.gpu_temp), cfg.curve_points)
            backend.set_fan_duty(target, target)

        if CAELESTIA_SCHEME.exists():
            try:
                mtime = CAELESTIA_SCHEME.stat().st_mtime
                if mtime != last_scheme_mtime:
                    last_scheme_mtime = mtime
                    sync_apps_to_caelestia()
                    if cfg.kbd_effect_mode == "sw_hypr":
                        cols = load_caelestia_colours()
                        p = cols.get("primary", "")
                        if len(p) == 6:
                            backend.set_kbd_color(int(p[0:2], 16), int(p[2:4], 16), int(p[4:6], 16))
            except Exception:
                pass

        time.sleep(2)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
