#!/usr/bin/env python3
"""Headless background daemon for Acer ALG AL15G-53 Control Center.

Restores saved profile on login, maintains custom fan curves, drives
music-reactive & software keyboard RGB effects, and syncs IDE/GTK themes
to Caelestia's scheme.json.
"""

from __future__ import annotations

import colorsys
import math
import signal
import sys
import time
from typing import Tuple

from alg_backend import AcerAlgBackend, AppConfig
from alg_music_theme import (
    CAELESTIA_SCHEME,
    MusicReactiveEngine,
    load_caelestia_colours,
    sync_apps_to_caelestia,
)

RUNNING = True


def _stop(_sig: int, _frame: object) -> None:
    global RUNNING
    RUNNING = False


def _hex_to_rgb(hex_str: str) -> Tuple[int, int, int]:
    h = hex_str.lstrip("#")
    if len(h) != 6:
        return (0, 200, 255)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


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

    music = MusicReactiveEngine()
    music.start()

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
    last_cfg_check = 0.0
    last_fan_check = 0.0
    last_rgb_step = 0.0
    phase = 0.0
    last_sent_rgb: Tuple[int, int, int] | None = None

    while RUNNING:
        now = time.monotonic()

        if now - last_cfg_check >= 0.8:
            cfg = AppConfig.load()
            last_cfg_check = now

        if now - last_fan_check >= 2.0:
            last_fan_check = now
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
                except Exception:
                    pass

        mode = cfg.kbd_effect_mode
        if mode.startswith("music_") or (mode.startswith("sw_") and mode != "sw_hypr"):
            if mode == "music_wave" and (now - last_rgb_step < 6.0):
                time.sleep(0.5)
                continue
            last_rgb_step = now

            playing, _t, _a, pal, bass, mid, high = music.snapshot()
            phase = (phase + (0.6 if mode == "music_wave" else 0.022)) % (2 * math.pi)
            r, g, b = cfg.kbd_color

            if mode.startswith("music_"):
                if not playing:
                    cols = load_caelestia_colours()
                    r, g, b = _hex_to_rgb(cols.get("primary", "c2c1ff"))
                else:
                    c1 = pal[0]
                    c2 = pal[1] if len(pal) > 1 else c1
                    if mode == "music_cover":
                        r, g, b = c1
                    elif mode == "music_wave":
                        # Slow, smooth breathing wave between cover art primary & secondary colors
                        mix = 0.5 + 0.5 * math.sin(phase)
                        pulse = 0.60 + 0.40 * (0.5 + 0.5 * math.cos(phase * 0.5))
                        r = min(255, round((c1[0] * (1 - mix) + c2[0] * mix) * pulse))
                        g = min(255, round((c1[1] * (1 - mix) + c2[1] * mix) * pulse))
                        b = min(255, round((c1[2] * (1 - mix) + c2[2] * mix) * pulse))
                    elif mode == "music_beat":
                        energy = max(0.18, min(1.0, bass * 1.4))
                        r = round(c1[0] * energy)
                        g = round(c1[1] * energy)
                        b = round(c1[2] * energy)
                    else:  # music_spectrum
                        hue = (0.65 - bass * 0.45 + mid * 0.2 + high * 0.15) % 1.0
                        val = max(0.25, min(1.0, 0.3 + (bass + mid + high) * 0.45))
                        r, g, b = [round(c * 255) for c in colorsys.hsv_to_rgb(hue, 0.95, val)]
            elif mode == "sw_rainbow":
                r, g, b = [round(c * 255) for c in colorsys.hsv_to_rgb(phase / (2 * math.pi), 1.0, 1.0)]
            elif mode == "sw_breath":
                lvl = 0.1 + 0.9 * (0.5 + 0.5 * math.sin(phase))
                r, g, b = round(r * lvl), round(g * lvl), round(b * lvl)
            elif mode == "sw_aurora":
                hue = 0.36 + 0.38 * (0.5 + 0.5 * math.sin(phase))
                r, g, b = [round(c * 255) for c in colorsys.hsv_to_rgb(hue, 0.95, 1.0)]
            elif mode == "sw_strobe":
                if math.sin(phase * 2.5) <= 0:
                    r, g, b = 0, 0, 0
            elif mode == "sw_temp":
                t = backend.read_telemetry(poll_nvidia=False)
                ratio = max(0.0, min(1.0, (t.cpu_temp - 40) / 45.0))
                r, g, b = [round(c * 255) for c in colorsys.hsv_to_rgb((1.0 - ratio) * 0.62, 1.0, 1.0)]

            if (r, g, b) != last_sent_rgb:
                backend.set_kbd_color(r, g, b)
                last_sent_rgb = (r, g, b)
            time.sleep(0.12)
        elif mode == "sw_hypr":
            cols = load_caelestia_colours()
            r, g, b = _hex_to_rgb(cols.get("primary", "c2c1ff"))
            if (r, g, b) != last_sent_rgb:
                backend.set_kbd_color(r, g, b)
                last_sent_rgb = (r, g, b)
            time.sleep(1.0)
        else:
            time.sleep(1.0)

    music.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
