"""Music-reactive RGB (MPRIS + Cover Art + Cava) and Caelestia app theme syncer."""

from __future__ import annotations

import colorsys
import io
import json
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image

CAELESTIA_SCHEME = Path.home() / ".local" / "state" / "caelestia" / "scheme.json"

IDE_SETTINGS_PATHS = [
    Path.home() / ".config" / "Antigravity IDE" / "User" / "settings.json",
    Path.home() / ".config" / "Code" / "User" / "settings.json",
    Path.home() / ".config" / "VSCodium" / "User" / "settings.json",
]


def load_caelestia_colours() -> Dict[str, str]:
    if not CAELESTIA_SCHEME.exists():
        return {}
    try:
        data = json.loads(CAELESTIA_SCHEME.read_text())
        return data.get("colours", {})
    except Exception:
        return {}


def sync_apps_to_caelestia() -> bool:
    """Sync Antigravity IDE, VS Code, VSCodium, and GTK3/4 colors to Caelestia's scheme.json."""
    cols = load_caelestia_colours()
    if not cols:
        return False

    def hx(key: str, fallback: str) -> str:
        val = cols.get(key, fallback).lstrip("#")
        return f"#{val}"

    bg = hx("surface", "131317")
    bg_low = hx("surfaceContainerLow", "1c1b1f")
    bg_card = hx("surfaceContainer", "201f23")
    bg_high = hx("surfaceContainerHigh", "2a292e")
    fg = hx("onSurface", "e5e1e7")
    fg_muted = hx("onSurfaceVariant", "c8c5d1")
    primary = hx("primary", "c2c1ff")
    on_primary = hx("onPrimary", "2a2a60")
    primary_c = hx("primaryContainer", "7171ac")
    border = hx("outlineVariant", "47464f")

    ide_custom = {
        "editor.background": bg,
        "editor.foreground": fg,
        "editorGroupHeader.tabsBackground": bg_low,
        "tab.activeBackground": bg,
        "tab.inactiveBackground": bg_low,
        "tab.activeBorderTop": primary,
        "sideBar.background": bg_low,
        "sideBar.foreground": fg_muted,
        "sideBarSectionHeader.background": bg_card,
        "activityBar.background": bg_low,
        "activityBar.foreground": primary,
        "activityBarBadge.background": primary,
        "activityBarBadge.foreground": on_primary,
        "titleBar.activeBackground": bg_low,
        "titleBar.activeForeground": fg,
        "statusBar.background": bg_card,
        "statusBar.foreground": fg,
        "panel.background": bg_low,
        "panel.border": border,
        "input.background": bg_card,
        "input.border": border,
        "focusBorder": primary,
        "button.background": primary,
        "button.foreground": on_primary,
        "button.hoverBackground": primary_c,
        "list.activeSelectionBackground": bg_high,
        "list.activeSelectionForeground": primary,
        "list.hoverBackground": bg_card,
        "textLink.foreground": primary,
    }

    for spath in IDE_SETTINGS_PATHS:
        if not spath.parent.exists():
            continue
        try:
            cur = {}
            if spath.exists():
                cur = json.loads(spath.read_text())
            if cur.get("workbench.colorCustomizations") != ide_custom:
                cur["workbench.colorCustomizations"] = ide_custom
                spath.write_text(json.dumps(cur, indent=4))
        except Exception:
            pass

    gtk_css = f"""@define-color accent_color {primary};
@define-color accent_bg_color {primary};
@define-color accent_fg_color {on_primary};
@define-color window_bg_color {bg};
@define-color window_fg_color {fg};
@define-color view_bg_color {bg};
@define-color view_fg_color {fg};
@define-color headerbar_bg_color {bg_low};
@define-color headerbar_fg_color {fg};
@define-color card_bg_color {bg_card};
@define-color card_fg_color {fg};
@define-color sidebar_bg_color {bg_low};
@define-color sidebar_fg_color {fg};
@define-color popover_bg_color {bg_card};
@define-color popover_fg_color {fg};
"""
    for gtk_dir in ("gtk-3.0", "gtk-4.0"):
        d = Path.home() / ".config" / gtk_dir
        d.mkdir(parents=True, exist_ok=True)
        (d / "colors.css").write_text(gtk_css)
        gcss = d / "gtk.css"
        if not gcss.exists() or "colors.css" not in gcss.read_text():
            gcss.write_text('@import url("colors.css");\n')

    return True


def fetch_musicbrainz_cover_url(title: str, artist: str) -> str:
    """Query MusicBrainz recording/release API and return Cover Art Archive front URL."""
    if not title:
        return ""
    headers = {"User-Agent": "AcerAlgControlCenter/1.0 (https://github.com/singhalsparsh/acer-alg-al15g-53)"}
    q = f'recording:"{title}"'
    if artist:
        q += f' AND artist:"{artist}"'
    url = f"https://musicbrainz.org/ws/2/recording/?query={urllib.parse.quote(q)}&fmt=json&limit=5"
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for rec in data.get("recordings", []):
            for rel in rec.get("releases", []):
                mbid = rel.get("id")
                if not mbid:
                    continue
                caa_url = f"https://coverartarchive.org/release/{mbid}/front-250"
                try:
                    head_req = urllib.request.Request(caa_url, headers=headers, method="HEAD")
                    with urllib.request.urlopen(head_req, timeout=6) as hresp:
                        if hresp.status in (200, 307):
                            return caa_url
                except Exception:
                    continue
    except Exception:
        pass
    return ""


def extract_cover_palette(art_url: str, title: str = "", artist: str = "") -> List[Tuple[int, int, int]]:
    """Fetch cover via MusicBrainz + Cover Art Archive (fallback: MPRIS artUrl) and extract 2 vibrant colors."""
    headers = {"User-Agent": "AcerAlgControlCenter/1.0 (https://github.com/singhalsparsh/acer-alg-al15g-53)"}
    candidates: List[str] = []
    if title:
        mb_url = fetch_musicbrainz_cover_url(title, artist)
        if mb_url:
            candidates.append(mb_url)
    if art_url:
        candidates.append(art_url)

    raw = b""
    for u in candidates:
        try:
            if u.startswith("file://"):
                raw = Path(u[7:]).read_bytes()
            elif u.startswith("http"):
                req = urllib.request.Request(u, headers=headers)
                with urllib.request.urlopen(req, timeout=10) as resp:
                    raw = resp.read()
            if raw:
                break
        except Exception:
            raw = b""
    if not raw:
        return []

    try:

        img = Image.open(io.BytesIO(raw)).convert("RGB").resize((48, 48))
        quant = img.quantize(colors=8, method=Image.Quantize.MEDIANCUT).convert("RGB")
        pixels = list(quant.getdata())

        scored: List[Tuple[float, Tuple[int, int, int]]] = []
        seen = set()
        for r, g, b in pixels:
            if (r, g, b) in seen:
                continue
            seen.add((r, g, b))
            h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            if v < 0.15 or s < 0.18:
                continue
            # Boost saturation & brightness so LEDs show vivid, accurate cover colors
            vr, vg, vb = [round(c * 255) for c in colorsys.hsv_to_rgb(h, min(1.0, max(0.85, s * 1.25)), 1.0)]
            score = s * 2.5 + v
            scored.append((score, (vr, vg, vb)))

        scored.sort(key=lambda x: x[0], reverse=True)
        if not scored:
            return [(0, 200, 255), (168, 85, 247)]
        c1 = scored[0][1]
        h1, _, _ = colorsys.rgb_to_hsv(c1[0] / 255.0, c1[1] / 255.0, c1[2] / 255.0)
        # Pick a secondary color that is visibly distinct for wave animations
        c2 = None
        for _s, cand in scored[1:]:
            h2, _, _ = colorsys.rgb_to_hsv(cand[0] / 255.0, cand[1] / 255.0, cand[2] / 255.0)
            dh = min(abs(h1 - h2), 1.0 - abs(h1 - h2))
            if dh > 0.12:
                c2 = cand
                break
        if c2 is None:
            c2 = tuple(round(c * 255) for c in colorsys.hsv_to_rgb((h1 + 0.14) % 1.0, 1.0, 0.45))
        return [c1, c2]
    except Exception:
        return []


class MusicReactiveEngine:
    """Background MPRIS + Cava audio/cover-art tracker."""

    def __init__(self) -> None:
        self.playing: bool = False
        self.title: str = ""
        self.artist: str = ""
        self.art_url: str = ""
        self.palette: List[Tuple[int, int, int]] = [(0, 200, 255), (168, 85, 247)]
        self.bass: float = 0.0
        self.mid: float = 0.0
        self.high: float = 0.0
        self._stop = False
        self._cava_proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()

    def start(self) -> None:
        threading.Thread(target=self._mpris_loop, daemon=True).start()
        threading.Thread(target=self._cava_loop, daemon=True).start()

    def stop(self) -> None:
        self._stop = True
        if self._cava_proc:
            try:
                self._cava_proc.terminate()
            except Exception:
                pass

    def _mpris_loop(self) -> None:
        last_url = ""
        while not self._stop:
            try:
                out = subprocess.check_output(
                    [
                        "playerctl",
                        "metadata",
                        "--format",
                        "{{status}}|{{title}}|{{artist}}|{{mpris:artUrl}}",
                    ],
                    text=True,
                    timeout=1.5,
                    stderr=subprocess.DEVNULL,
                ).strip()
                parts = out.split("|", 3)
                if len(parts) == 4:
                    status, title, artist, art_url = parts
                    playing = status.lower() == "playing"
                    with self._lock:
                        self.playing = playing
                        self.title = title
                        self.artist = artist
                        self.art_url = art_url
                    track_key = f"{title}|{artist}|{art_url}"
                    if track_key and track_key != last_url:
                        pal = extract_cover_palette(art_url, title=title, artist=artist)
                        if pal:
                            with self._lock:
                                self.palette = pal
                        last_url = track_key
                else:
                    with self._lock:
                        self.playing = False
            except Exception:
                with self._lock:
                    self.playing = False
            time.sleep(1.5)

    def _cava_loop(self) -> None:
        cfg_file = tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False)
        cfg_file.write(
            "[general]\n"
            "framerate = 20\n"
            "bars = 6\n"
            "[output]\n"
            "method = raw\n"
            "raw_target = /dev/stdout\n"
            "data_format = ascii\n"
            "ascii_max_range = 100\n"
        )
        cfg_file.close()
        while not self._stop:
            try:
                self._cava_proc = subprocess.Popen(
                    ["cava", "-p", cfg_file.name],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
                assert self._cava_proc.stdout is not None
                for line in self._cava_proc.stdout:
                    if self._stop:
                        break
                    vals = [int(x) for x in line.strip().strip(";").split(";") if x.isdigit()]
                    if len(vals) >= 6:
                        with self._lock:
                            self.bass = min(1.0, (vals[0] + vals[1]) / 200.0)
                            self.mid = min(1.0, (vals[2] + vals[3]) / 200.0)
                            self.high = min(1.0, (vals[4] + vals[5]) / 200.0)
            except Exception:
                time.sleep(2)
            time.sleep(1)

    def snapshot(self) -> Tuple[bool, str, str, List[Tuple[int, int, int]], float, float, float]:
        with self._lock:
            return (
                self.playing,
                self.title,
                self.artist,
                list(self.palette),
                self.bass,
                self.mid,
                self.high,
            )
