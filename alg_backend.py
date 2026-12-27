"""Backend for Acer ALG AL15G-53 Control Center (CLV0001 sysfs + NVIDIA + Battery)."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SYSFS_BASE = Path("/sys/bus/platform/devices/CLV0001:00")
BAT_BASE = Path("/sys/class/power_supply/BAT0")
CONFIG_DIR = Path.home() / ".config" / "acer-alg-control"
CONFIG_FILE = CONFIG_DIR / "config.json"


@dataclass
class Telemetry:
    cpu_temp: int = 0
    gpu_temp: int = 0
    cpu_duty: int = 0
    gpu_duty: int = 0
    cpu_rpm: int = 0
    gpu_rpm: int = 0
    nv_temp: Optional[int] = None
    nv_power_w: Optional[float] = None
    nv_util: Optional[int] = None
    nv_gr_mhz: Optional[int] = None
    nv_mem_mhz: Optional[int] = None
    nv_state: str = "Idle (D3cold)"
    bat_pct: int = 0
    bat_status: str = "Unknown"
    bat_health_pct: int = 100
    bat_voltage_v: float = 0.0
    driver_loaded: bool = False


@dataclass
class AppConfig:
    fan_mode: str = "auto"  # "auto", "manual", "curve", "max"
    manual_cpu_pct: int = 50
    manual_gpu_pct: int = 50
    curve_points: List[Tuple[int, int]] = field(
        default_factory=lambda: [(45, 25), (60, 45), (75, 70), (88, 100)]
    )
    power_mode: int = 0  # 0=Balanced, 1=Performance, 2=Quiet, 5=PowerSave
    kbd_brightness: int = 100
    kbd_color: Tuple[int, int, int] = (0, 195, 255)
    kbd_effect_mode: str = "static"  # "static", "hw_7".."hw_11", "sw_rainbow", "sw_temp"
    bat_limit_enabled: bool = False
    bat_start: int = 70
    bat_stop: int = 80
    restore_on_start: bool = True

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(asdict(self), indent=2))

    @classmethod
    def load(cls) -> "AppConfig":
        if not CONFIG_FILE.exists():
            return cls()
        try:
            raw = json.loads(CONFIG_FILE.read_text())
            cfg = cls()
            for k, v in raw.items():
                if hasattr(cfg, k):
                    if k == "curve_points":
                        v = [tuple(pt) for pt in v]
                    elif k == "kbd_color":
                        v = tuple(v)
                    setattr(cfg, k, v)
            return cfg
        except Exception:
            return cls()


class AcerAlgBackend:
    """Thread-safe hardware interface for CLV0001 sysfs & system sensors."""

    def __init__(self) -> None:
        self.sysfs = SYSFS_BASE

    def is_driver_loaded(self) -> bool:
        return (self.sysfs / "telemetry").exists()

    def _read_sysfs(self, name: str) -> str:
        return (self.sysfs / name).read_text().strip()

    def _write_sysfs(self, name: str, value: str) -> Tuple[bool, str]:
        path = self.sysfs / name
        if not path.exists():
            return False, f"Sysfs node {name} not found (is acer_alg_ec loaded?)"
        try:
            path.write_text(value)
            return True, ""
        except PermissionError:
            return False, f"Permission denied writing {name}. Check udev rule."
        except OSError as exc:
            return False, f"I/O error writing {name}: {exc}"

    def read_telemetry(self, poll_nvidia: bool = True) -> Telemetry:
        t = Telemetry()
        t.driver_loaded = self.is_driver_loaded()
        if t.driver_loaded:
            try:
                for line in self._read_sysfs("telemetry").splitlines():
                    if "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k == "cpu_temp":
                        t.cpu_temp = int(v)
                    elif k == "gpu_temp":
                        t.gpu_temp = int(v)
                    elif k == "cpu_duty":
                        t.cpu_duty = int(v)
                    elif k == "gpu_duty":
                        t.gpu_duty = int(v)
                    elif k == "cpu_rpm":
                        t.cpu_rpm = int(v)
                    elif k == "gpu_rpm":
                        t.gpu_rpm = int(v)
            except Exception:
                pass

        # Battery sysfs
        if BAT_BASE.exists():
            try:
                t.bat_pct = int((BAT_BASE / "capacity").read_text().strip())
                t.bat_status = (BAT_BASE / "status").read_text().strip()
                t.bat_voltage_v = int((BAT_BASE / "voltage_now").read_text().strip()) / 1e6
                full = int((BAT_BASE / "charge_full").read_text().strip())
                design = int((BAT_BASE / "charge_full_design").read_text().strip())
                if design > 0:
                    t.bat_health_pct = min(100, round(full * 100 / design))
            except Exception:
                pass

        # NVIDIA GPU (only if awake or explicitly requested)
        if poll_nvidia:
            self._poll_nvidia(t)

        return t

    def _poll_nvidia(self, t: Telemetry) -> None:
        # Check runtime PM status first so we don't wake dGPU unnecessarily if suspended
        pm_path = Path("/sys/bus/pci/devices/0000:01:00.0/power/runtime_status")
        if pm_path.exists():
            try:
                if pm_path.read_text().strip() == "suspended":
                    t.nv_state = "Suspended (D3cold)"
                    return
            except Exception:
                pass
        try:
            out = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=temperature.gpu,power.draw,utilization.gpu,clocks.gr,clocks.mem",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                timeout=1.5,
                stderr=subprocess.DEVNULL,
            ).strip()
            parts = [p.strip() for p in out.split(",")]
            if len(parts) >= 5:
                t.nv_temp = int(float(parts[0]))
                t.nv_power_w = float(parts[1])
                t.nv_util = int(float(parts[2]))
                t.nv_gr_mhz = int(float(parts[3]))
                t.nv_mem_mhz = int(float(parts[4]))
                t.nv_state = "Active"
                if t.gpu_temp == 0 and t.nv_temp is not None:
                    t.gpu_temp = t.nv_temp
        except Exception:
            pass

    # ---- Fan Control ----

    def set_fan_auto(self) -> Tuple[bool, str]:
        return self._write_sysfs("fan_auto", "1")

    def set_fan_duty(self, cpu_pct: int, gpu_pct: int) -> Tuple[bool, str]:
        cpu_pct = max(0, min(100, int(cpu_pct)))
        gpu_pct = max(0, min(100, int(gpu_pct)))
        return self._write_sysfs("fan_duty", f"{cpu_pct} {gpu_pct}")

    @staticmethod
    def interpolate_curve(temp: int, points: List[Tuple[int, int]]) -> int:
        pts = sorted(points, key=lambda p: p[0])
        if not pts:
            return 40
        if temp <= pts[0][0]:
            return pts[0][1]
        if temp >= pts[-1][0]:
            return pts[-1][1]
        for (t0, d0), (t1, d1) in zip(pts, pts[1:]):
            if t0 <= temp <= t1:
                if t1 == t0:
                    return d1
                ratio = (temp - t0) / (t1 - t0)
                return round(d0 + ratio * (d1 - d0))
        return 50

    # ---- Keyboard RGB ----

    def set_kbd_color(self, r: int, g: int, b: int) -> Tuple[bool, str]:
        r = max(0, min(255, int(r)))
        g = max(0, min(255, int(g)))
        b = max(0, min(255, int(b)))
        return self._write_sysfs("kbd_color", f"{r} {g} {b}")

    def set_kbd_zone(self, zone: int, r: int, g: int, b: int) -> Tuple[bool, str]:
        return self._write_sysfs("kbd_zone", f"{zone} {r} {g} {b}")

    def set_kbd_brightness(self, pct: int) -> Tuple[bool, str]:
        pct = max(0, min(100, int(pct)))
        return self._write_sysfs("kbd_brightness", str(pct))

    def set_kbd_hw_effect(self, mode: int) -> Tuple[bool, str]:
        return self._write_sysfs("kbd_effect", str(mode))

    # ---- Power & Battery ----

    def set_power_mode(self, mode: int) -> Tuple[bool, str]:
        return self._write_sysfs("power_mode", str(mode))

    def get_battery_limit(self) -> Tuple[bool, int, int]:
        try:
            parts = self._read_sysfs("battery_limit").split()
            if len(parts) == 3:
                return bool(int(parts[0])), int(parts[1]), int(parts[2])
        except Exception:
            pass
        return False, 95, 100

    def set_battery_limit(self, enabled: bool, start: int, stop: int) -> Tuple[bool, str]:
        en = 1 if enabled else 0
        start = max(40, min(95, int(start)))
        stop = max(start + 5, min(100, int(stop)))
        return self._write_sysfs("battery_limit", f"{en} {start} {stop}")

    # ---- Hardware Toggles ----

    def get_hw_status(self) -> Dict[str, bool]:
        res = {"camera": True, "touchpad": True, "bluetooth": True}
        try:
            for line in self._read_sysfs("hw_status").splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    res[k] = int(v) == 1
        except Exception:
            pass
        return res

    def set_hw_toggle(self, name: str, enabled: bool) -> Tuple[bool, str]:
        return self._write_sysfs("hw_toggle", f"{name} {1 if enabled else 0}")

    def get_features_hex(self) -> str:
        try:
            return self._read_sysfs("features")
        except Exception:
            return "N/A"
