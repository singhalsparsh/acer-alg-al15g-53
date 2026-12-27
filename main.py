#!/usr/bin/env python3
"""Acer ALG AL15G-53 Control Center — Modern GTK4 + Libadwaita GUI with Hyprland Theme Sync."""

from __future__ import annotations

import colorsys
import json
import math
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from alg_backend import AcerAlgBackend, AppConfig, Telemetry  # noqa: E402
from alg_music_theme import MusicReactiveEngine, sync_apps_to_caelestia  # noqa: E402

APP_ID = "dev.sparsh.AcerAlgControl"
HYPR_COLORS_PATH = Path.home() / ".config" / "hypr" / "colors.conf"
NOCTALIA_CSS_PATH = Path.home() / ".config" / "gtk-4.0" / "noctalia.css"
CAELESTIA_SCHEME_PATH = Path.home() / ".local" / "state" / "caelestia" / "scheme.json"

RGB_PRESETS: List[Tuple[str, Tuple[int, int, int]]] = [
    ("Nitro Red", (255, 28, 52)),
    ("Cyber Cyan", (0, 200, 255)),
    ("Acer Teal", (0, 212, 170)),
    ("Neon Purple", (168, 85, 247)),
    ("Electric Blue", (59, 130, 246)),
    ("Emerald", (34, 197, 94)),
    ("Solar Amber", (245, 158, 11)),
    ("Hot Pink", (236, 72, 153)),
    ("Ice White", (240, 248, 255)),
    ("Off", (0, 0, 0)),
]

POWER_MODES = [
    (2, "Quiet", "Low fan noise &amp; reduced power limits"),
    (0, "Balanced", "Everyday performance &amp; acoustics (Default)"),
    (1, "Performance", "Maximum CPU/GPU boost &amp; aggressive cooling"),
    (5, "Power Saver", "Extended battery life for unplugged use"),
]


def parse_hypr_theme() -> Dict[str, str]:
    """Read live theme colors from Hyprland colors.conf & Noctalia GTK4 CSS."""
    theme = {
        "bg": "#131318",
        "card": "#1f1f25",
        "fg": "#e4e1e9",
        "primary": "#00c8ff",
        "on_primary": "#00202b",
        "secondary": "#a855f7",
        "border": "#3a3a48",
    }

    if HYPR_COLORS_PATH.exists():
        try:
            text = HYPR_COLORS_PATH.read_text()
            vars_map: Dict[str, str] = {}
            for m in re.finditer(r"^\$(\w+)\s*=\s*rgba\(([0-9a-fA-F]{6})[0-9a-fA-F]{2}\)", text, re.M):
                vars_map[m.group(1)] = f"#{m.group(2)}"
            if "background" in vars_map:
                theme["bg"] = vars_map["background"]
            if "surface_container" in vars_map:
                theme["card"] = vars_map["surface_container"]
            elif "surface" in vars_map:
                theme["card"] = vars_map["surface"]
            if "on_surface" in vars_map:
                theme["fg"] = vars_map["on_surface"]
            if "primary" in vars_map:
                theme["primary"] = vars_map["primary"]
            if "on_primary" in vars_map:
                theme["on_primary"] = vars_map["on_primary"]
            if "secondary" in vars_map:
                theme["secondary"] = vars_map["secondary"]
            if "outline_variant" in vars_map:
                theme["border"] = vars_map["outline_variant"]
        except Exception:
            pass

    if NOCTALIA_CSS_PATH.exists():
        try:
            css = NOCTALIA_CSS_PATH.read_text()
            for key, var in [
                ("bg", "window_bg_color"),
                ("card", "card_bg_color"),
                ("fg", "window_fg_color"),
                ("primary", "accent_color"),
                ("on_primary", "accent_fg_color"),
            ]:
                m = re.search(rf"@define-color\s+{var}\s+(#[0-9a-fA-F]{{6}});", css)
                if m:
                    theme[key] = m.group(1)
        except Exception:
            pass

    if CAELESTIA_SCHEME_PATH.exists():
        try:
            data = json.loads(CAELESTIA_SCHEME_PATH.read_text())
            cols = data.get("colours", {})
            for dst, src in [
                ("bg", "surface"),
                ("card", "surfaceContainer"),
                ("fg", "onSurface"),
                ("primary", "primary"),
                ("on_primary", "onPrimary"),
                ("secondary", "secondary"),
                ("border", "outlineVariant"),
            ]:
                if src in cols and len(cols[src]) == 6:
                    theme[dst] = f"#{cols[src]}"
        except Exception:
            pass

    return theme


def hex_to_rgb(hex_str: str) -> Tuple[int, int, int]:
    h = hex_str.lstrip("#")
    if len(h) != 6:
        return (0, 200, 255)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


class AcerAlgWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title="Acer ALG Control Center")
        self.set_default_size(1040, 720)
        self.set_size_request(780, 560)

        self.backend = AcerAlgBackend()
        self.config = AppConfig.load()
        self.music = MusicReactiveEngine()
        self.music.start()
        self._fx_phase = 0.0
        self._fx_speed = 5
        self._secondary_color: Tuple[int, int, int] = (168, 85, 247)
        self._syncing_ui = False
        self._last_telemetry = Telemetry()
        self._theme = parse_hypr_theme()
        sync_apps_to_caelestia()

        self._theme_provider = Gtk.CssProvider()
        self._kbd_provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._theme_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._kbd_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )

        self._apply_hypr_theme_css()
        self._build_ui()
        self._setup_theme_watchers()
        self._apply_saved_config_on_start()
        self._refresh_telemetry()

        # Fast 150ms tick for smooth software RGB animations, telemetry every 1.5s
        self._tick_count = 0
        GLib.timeout_add(150, self._on_fast_tick)

    # ---- Dynamic Hyprland Theme Sync ----

    def _apply_hypr_theme_css(self) -> None:
        self._theme = parse_hypr_theme()
        t = self._theme
        swatch_css = "\n".join(
            f".swatch-{i} {{ background: rgb({r},{g},{b}); }}"
            for i, (_n, (r, g, b)) in enumerate(RGB_PRESETS)
        )
        css = f"""
        @define-color accent_color {t['primary']};
        @define-color accent_bg_color {t['primary']};
        @define-color accent_fg_color {t['on_primary']};
        @define-color window_bg_color {t['bg']};
        @define-color view_bg_color {t['bg']};
        @define-color card_bg_color {t['card']};
        @define-color sidebar_bg_color {t['card']};
        @define-color headerbar_bg_color {t['bg']};

        .hero-banner {{
            background: linear-gradient(135deg, alpha({t['primary']}, 0.18), alpha({t['secondary']}, 0.10));
            border: 1px solid alpha({t['primary']}, 0.35);
            border-radius: 18px;
            padding: 18px 22px;
        }}
        .metric-card {{
            background-color: alpha({t['card']}, 0.92);
            border: 1px solid alpha({t['border']}, 0.75);
            border-radius: 16px;
            padding: 18px;
            transition: border-color 200ms ease;
        }}
        .metric-card:hover {{
            border-color: alpha({t['primary']}, 0.65);
        }}
        .metric-title {{
            font-size: 11px;
            font-weight: 800;
            letter-spacing: 0.08em;
            opacity: 0.68;
        }}
        .metric-value {{
            font-size: 32px;
            font-weight: 800;
        }}
        .metric-sub {{
            font-size: 13px;
            opacity: 0.82;
        }}
        .temp-cool {{ color: #38bdf8; }}
        .temp-warm {{ color: #f59e0b; }}
        .temp-hot  {{ color: #ef4444; }}
        .theme-pill {{
            background-color: alpha({t['primary']}, 0.16);
            color: {t['primary']};
            border: 1px solid alpha({t['primary']}, 0.4);
            border-radius: 999px;
            padding: 4px 12px;
            font-size: 12px;
            font-weight: 700;
        }}
        .swatch-btn {{
            min-width: 32px;
            min-height: 32px;
            border-radius: 999px;
            border: 2px solid alpha(white, 0.22);
            padding: 0;
        }}
        .swatch-btn:hover {{
            border-color: {t['primary']};
        }}
        .kbd-chassis {{
            background-color: #101014;
            border-radius: 16px;
            padding: 16px;
            border: 2px solid alpha({t['border']}, 0.8);
        }}
        .kbd-key {{
            min-width: 28px;
            min-height: 24px;
            border-radius: 6px;
            background-color: #1d1d24;
            border-bottom: 2px solid rgba(0,0,0,0.6);
        }}
        .curve-canvas {{
            background-color: alpha({t['card']}, 0.85);
            border: 1px solid alpha({t['border']}, 0.75);
            border-radius: 16px;
        }}
        {swatch_css}
        """
        self._theme_provider.load_from_data(css.encode())

    def _setup_theme_watchers(self) -> None:
        self._monitors: List[Gio.FileMonitor] = []
        for path in (HYPR_COLORS_PATH, NOCTALIA_CSS_PATH, CAELESTIA_SCHEME_PATH):
            if path.exists():
                gfile = Gio.File.new_for_path(str(path))
                mon = gfile.monitor_file(Gio.FileMonitorFlags.NONE, None)
                mon.connect("changed", self._on_theme_file_changed)
                self._monitors.append(mon)

    def _on_theme_file_changed(self, _mon: Gio.FileMonitor, _f1: Gio.File, _f2: Optional[Gio.File], event: Gio.FileMonitorEvent) -> None:
        if event in (Gio.FileMonitorEvent.CHANGED, Gio.FileMonitorEvent.CREATED, Gio.FileMonitorEvent.CHANGES_DONE_HINT):
            self._apply_hypr_theme_css()
            sync_apps_to_caelestia()
            if hasattr(self, "theme_pill"):
                self.theme_pill.set_text(f"Caelestia • {self._theme['primary'].upper()}")
            if hasattr(self, "curve_area"):
                self.curve_area.queue_draw()
            if self.config.kbd_effect_mode == "sw_hypr":
                r, g, b = hex_to_rgb(self._theme["primary"])
                self.backend.set_kbd_color(r, g, b)
                self._update_kbd_preview(r, g, b)

    def _toast(self, msg: str) -> None:
        self.toast_overlay.add_toast(Adw.Toast.new(msg))

    def _check_ok(self, res: Tuple[bool, str], ok_msg: str = "") -> bool:
        ok, err = res
        if not ok and err:
            self._toast(err)
        elif ok and ok_msg:
            self._toast(ok_msg)
        return ok

    # ---- Layout ----

    def _build_ui(self) -> None:
        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        split = Adw.NavigationSplitView()
        self.toast_overlay.set_child(split)

        sidebar_page = Adw.NavigationPage.new(Gtk.Box(), "Acer ALG")
        sidebar_toolbar = Adw.ToolbarView()
        sidebar_header = Adw.HeaderBar()
        sidebar_header.set_show_end_title_buttons(False)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        lbl_title = Gtk.Label(label="Acer ALG")
        lbl_title.add_css_class("heading")
        lbl_sub = Gtk.Label(label="AL15G-53 • Hyprland")
        lbl_sub.add_css_class("caption")
        lbl_sub.add_css_class("dim-label")
        title_box.append(lbl_title)
        title_box.append(lbl_sub)
        sidebar_header.set_title_widget(title_box)
        sidebar_toolbar.add_top_bar(sidebar_header)

        self.nav_list = Gtk.ListBox()
        self.nav_list.add_css_class("navigation-sidebar")
        self.nav_list.set_selection_mode(Gtk.SelectionMode.SINGLE)

        nav_items = [
            ("overview", "Overview", "speedometer-symbolic"),
            ("fans", "Fans & Cooling", "weather-windy-symbolic"),
            ("rgb", "Keyboard RGB", "input-keyboard-symbolic"),
            ("power", "Power & Battery", "battery-good-symbolic"),
            ("system", "System & Devices", "preferences-system-symbolic"),
        ]
        self._nav_keys: List[str] = []
        for key, label, icon_name in nav_items:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(spacing=12, margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
            box.append(Gtk.Image.new_from_icon_name(icon_name))
            box.append(Gtk.Label(label=label, xalign=0))
            row.set_child(box)
            self.nav_list.append(row)
            self._nav_keys.append(key)

        self.nav_list.connect("row-selected", self._on_nav_selected)
        sidebar_toolbar.set_content(self.nav_list)
        sidebar_page.set_child(sidebar_toolbar)
        split.set_sidebar(sidebar_page)

        content_page = Adw.NavigationPage.new(Gtk.Box(), "Overview")
        self.content_page = content_page
        content_toolbar = Adw.ToolbarView()
        content_header = Adw.HeaderBar()

        self.theme_pill = Gtk.Label(label=f"Hyprland • {self._theme['primary'].upper()}")
        self.theme_pill.add_css_class("theme-pill")
        content_header.pack_end(self.theme_pill)

        self.status_badge = Gtk.Label(label="CLV0001 Active")
        self.status_badge.add_css_class("caption")
        self.status_badge.add_css_class("success")
        content_header.pack_end(self.status_badge)

        content_toolbar.add_top_bar(content_header)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(150)

        self.stack.add_named(self._build_overview_page(), "overview")
        self.stack.add_named(self._build_fans_page(), "fans")
        self.stack.add_named(self._build_rgb_page(), "rgb")
        self.stack.add_named(self._build_power_page(), "power")
        self.stack.add_named(self._build_system_page(), "system")

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(self.stack)
        content_toolbar.set_content(scroll)
        content_page.set_child(content_toolbar)
        split.set_content(content_page)

        self.nav_list.select_row(self.nav_list.get_row_at_index(0))

    def _on_nav_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        idx = row.get_index()
        key = self._nav_keys[idx]
        titles = {
            "overview": "Overview",
            "fans": "Fans & Cooling",
            "rgb": "Keyboard RGB",
            "power": "Power & Battery",
            "system": "System & Devices",
        }
        self.stack.set_visible_child_name(key)
        self.content_page.set_title(titles[key])

    # ---- Page 1: Overview ----

    def _make_metric_card(self, title: str) -> Tuple[Gtk.Box, Gtk.Label, Gtk.Label, Gtk.ProgressBar]:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("metric-card")
        card.set_hexpand(True)

        lbl_t = Gtk.Label(label=title.upper(), xalign=0)
        lbl_t.add_css_class("metric-title")
        lbl_v = Gtk.Label(label="--", xalign=0)
        lbl_v.add_css_class("metric-value")
        lbl_s = Gtk.Label(label="...", xalign=0)
        lbl_s.add_css_class("metric-sub")

        bar = Gtk.ProgressBar()
        bar.set_fraction(0.0)

        card.append(lbl_t)
        card.append(lbl_v)
        card.append(lbl_s)
        card.append(bar)
        return card, lbl_v, lbl_s, bar

    def _build_overview_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20,
                      margin_top=22, margin_bottom=24, margin_start=24, margin_end=24)

        # Hero Banner
        hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero.add_css_class("hero-banner")
        hero_txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        h_title = Gtk.Label(label="Acer ALG AL15G-53", xalign=0)
        h_title.add_css_class("title-2")
        h_sub = Gtk.Label(
            label="i7-13620H • RTX 3050 6GB • Live Hyprland Theme Sync Active", xalign=0
        )
        h_sub.add_css_class("dim-label")
        hero_txt.append(h_title)
        hero_txt.append(h_sub)
        hero.append(hero_txt)

        btn_sync_rgb = Gtk.Button(label="Match Keyboard to Theme", valign=Gtk.Align.CENTER)
        btn_sync_rgb.add_css_class("suggested-action")
        btn_sync_rgb.connect("clicked", self._on_sync_kbd_to_hypr)
        hero.append(btn_sync_rgb)
        box.append(hero)

        # Metric cards row
        cards_grid = Gtk.Grid(column_spacing=16, row_spacing=16, column_homogeneous=True)
        cpu_card, self.ov_cpu_val, self.ov_cpu_sub, self.ov_cpu_bar = self._make_metric_card("CPU • i7-13620H")
        gpu_card, self.ov_gpu_val, self.ov_gpu_sub, self.ov_gpu_bar = self._make_metric_card("GPU • RTX 3050 6GB")
        bat_card, self.ov_bat_val, self.ov_bat_sub, self.ov_bat_bar = self._make_metric_card("Battery & Power")

        cards_grid.attach(cpu_card, 0, 0, 1, 1)
        cards_grid.attach(gpu_card, 1, 0, 1, 1)
        cards_grid.attach(bat_card, 2, 0, 1, 1)
        box.append(cards_grid)

        # Quick Power Profile
        prof_group = Adw.PreferencesGroup(title="Quick Performance Profile")
        prof_box = Gtk.Box(spacing=10, margin_top=6, margin_bottom=6)
        prof_box.set_homogeneous(True)
        self.ov_profile_btns: Dict[int, Gtk.ToggleButton] = {}
        first_btn = None
        for mode_id, name, _desc in POWER_MODES:
            btn = Gtk.ToggleButton(label=name)
            if first_btn is not None:
                btn.set_group(first_btn)
            else:
                first_btn = btn
            if mode_id == self.config.power_mode:
                btn.set_active(True)
            btn.connect("toggled", self._on_ov_profile_toggled, mode_id)
            prof_box.append(btn)
            self.ov_profile_btns[mode_id] = btn
        prof_group.add(prof_box)
        box.append(prof_group)

        # Quick Cooling & Lighting Actions
        actions_group = Adw.PreferencesGroup(title="Quick Controls")

        row_max = Adw.ActionRow(title="Max Cool (Turbo Fans)", subtitle="Set both CPU and GPU fans to 100% immediately")
        btn_max = Gtk.Button(label="Max Cool", valign=Gtk.Align.CENTER)
        btn_max.add_css_class("destructive-action")
        btn_max.connect("clicked", lambda _b: self._set_fan_mode("max"))
        btn_auto = Gtk.Button(label="Auto Fans", valign=Gtk.Align.CENTER)
        btn_auto.connect("clicked", lambda _b: self._set_fan_mode("auto"))
        btn_box = Gtk.Box(spacing=8)
        btn_box.append(btn_auto)
        btn_box.append(btn_max)
        row_max.add_suffix(btn_box)
        actions_group.add(row_max)

        row_rgb = Adw.ActionRow(title="Keyboard Backlight", subtitle="Quickly adjust keyboard brightness")
        self.ov_kbd_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 10)
        self.ov_kbd_scale.set_size_request(190, -1)
        self.ov_kbd_scale.set_value(self.config.kbd_brightness)
        self.ov_kbd_scale.connect("value-changed", self._on_kbd_brightness_changed)
        row_rgb.add_suffix(self.ov_kbd_scale)
        actions_group.add(row_rgb)

        box.append(actions_group)
        return box

    # ---- Page 2: Fans & Cooling ----

    def _build_fans_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20,
                      margin_top=22, margin_bottom=24, margin_start=24, margin_end=24)

        mode_group = Adw.PreferencesGroup(
            title="Fan Control Mode",
            description="Choose automatic EC control, fixed manual duty, custom temperature curve, or Max Cool."
        )
        mode_box = Gtk.Box(spacing=8, margin_top=4, margin_bottom=8)
        mode_box.set_homogeneous(True)
        self.fan_mode_btns: Dict[str, Gtk.ToggleButton] = {}
        first = None
        for key, lbl in [("auto", "Auto (EC)"), ("manual", "Manual Fixed"), ("curve", "Custom Curve"), ("max", "Max Cool (100%)")]:
            b = Gtk.ToggleButton(label=lbl)
            if first is not None:
                b.set_group(first)
            else:
                first = b
            if key == self.config.fan_mode:
                b.set_active(True)
            b.connect("toggled", self._on_fan_mode_btn, key)
            mode_box.append(b)
            self.fan_mode_btns[key] = b
        mode_group.add(mode_box)
        box.append(mode_group)

        # Manual sliders
        manual_group = Adw.PreferencesGroup(title="Manual Fan Speeds")
        self.cpu_fan_row = Adw.ActionRow(title="CPU Fan Duty", subtitle="Live: -- RPM")
        self.cpu_fan_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 5)
        self.cpu_fan_scale.set_size_request(240, -1)
        self.cpu_fan_scale.set_draw_value(True)
        self.cpu_fan_scale.set_value(self.config.manual_cpu_pct)
        self.cpu_fan_scale.connect("value-changed", self._on_manual_fan_changed)
        self.cpu_fan_row.add_suffix(self.cpu_fan_scale)
        manual_group.add(self.cpu_fan_row)

        self.gpu_fan_row = Adw.ActionRow(title="GPU Fan Duty", subtitle="Live: -- RPM")
        self.gpu_fan_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 5)
        self.gpu_fan_scale.set_size_request(240, -1)
        self.gpu_fan_scale.set_draw_value(True)
        self.gpu_fan_scale.set_value(self.config.manual_gpu_pct)
        self.gpu_fan_scale.connect("value-changed", self._on_manual_fan_changed)
        self.gpu_fan_row.add_suffix(self.gpu_fan_scale)
        manual_group.add(self.gpu_fan_row)
        box.append(manual_group)

        # Visual Fan Curve Chart
        self.curve_area = Gtk.DrawingArea()
        self.curve_area.add_css_class("curve-canvas")
        self.curve_area.set_content_height(190)
        self.curve_area.set_draw_func(self._draw_fan_curve)
        box.append(self.curve_area)

        # Custom Curve Points
        curve_group = Adw.PreferencesGroup(
            title="Custom Fan Curve Points",
            description="Applied automatically when 'Custom Curve' mode is active."
        )
        self.curve_spins: List[Tuple[Gtk.SpinButton, Gtk.SpinButton]] = []
        for idx, (temp, duty) in enumerate(self.config.curve_points):
            row = Adw.ActionRow(title=f"Point {idx + 1}")
            t_spin = Gtk.SpinButton.new_with_range(30, 95, 1)
            t_spin.set_value(temp)
            d_spin = Gtk.SpinButton.new_with_range(0, 100, 5)
            d_spin.set_value(duty)
            t_spin.connect("value-changed", self._on_curve_changed)
            d_spin.connect("value-changed", self._on_curve_changed)

            ctrl = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
            ctrl.append(Gtk.Label(label="Temp °C:"))
            ctrl.append(t_spin)
            ctrl.append(Gtk.Label(label="Fan %:"))
            ctrl.append(d_spin)
            row.add_suffix(ctrl)
            curve_group.add(row)
            self.curve_spins.append((t_spin, d_spin))
        box.append(curve_group)
        return box

    def _draw_fan_curve(self, _area: Gtk.DrawingArea, cr: object, w: int, h: int) -> None:
        pad_l, pad_r, pad_t, pad_b = 46, 20, 18, 28
        pw = max(10, w - pad_l - pad_r)
        ph = max(10, h - pad_t - pad_b)

        def to_xy(temp: float, duty: float) -> Tuple[float, float]:
            x = pad_l + ((max(30.0, min(95.0, temp)) - 30.0) / 65.0) * pw
            y = pad_t + (1.0 - max(0.0, min(100.0, duty)) / 100.0) * ph
            return x, y

        # Grid lines
        cr.set_line_width(1.0)
        for pct in (0, 25, 50, 75, 100):
            _, y = to_xy(30, pct)
            cr.set_source_rgba(1, 1, 1, 0.08)
            cr.move_to(pad_l, y)
            cr.line_to(w - pad_r, y)
            cr.stroke()
            cr.set_source_rgba(1, 1, 1, 0.5)
            cr.move_to(8, y + 4)
            cr.show_text(f"{pct}%")

        for tc in (30, 45, 60, 75, 90):
            x, _ = to_xy(tc, 0)
            cr.set_source_rgba(1, 1, 1, 0.08)
            cr.move_to(x, pad_t)
            cr.line_to(x, h - pad_b)
            cr.stroke()
            cr.set_source_rgba(1, 1, 1, 0.5)
            cr.move_to(x - 10, h - 8)
            cr.show_text(f"{tc}°C")

        pts = sorted(self.config.curve_points, key=lambda p: p[0])
        if pts:
            r, g, b = hex_to_rgb(self._theme["primary"])
            cr.set_source_rgb(r / 255.0, g / 255.0, b / 255.0)
            cr.set_line_width(3.0)
            x0, y0 = to_xy(pts[0][0], pts[0][1])
            cr.move_to(x0, y0)
            for tc, dc in pts[1:]:
                cr.line_to(*to_xy(tc, dc))
            cr.stroke()

            for tc, dc in pts:
                px, py = to_xy(tc, dc)
                cr.arc(px, py, 5.5, 0, 2 * math.pi)
                cr.fill()

        # Live CPU temp marker
        live_t = max(self._last_telemetry.cpu_temp, self._last_telemetry.gpu_temp)
        if live_t > 0:
            lx, _ = to_xy(live_t, 0)
            cr.set_source_rgba(0.96, 0.62, 0.04, 0.75)
            cr.set_line_width(1.5)
            cr.move_to(lx, pad_t)
            cr.line_to(lx, h - pad_b)
            cr.stroke()

    # ---- Page 3: Keyboard RGB ----

    def _build_rgb_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20,
                      margin_top=22, margin_bottom=24, margin_start=24, margin_end=24)

        # Visual Keyboard Chassis Preview
        chassis = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        chassis.add_css_class("kbd-chassis")

        hdr = Gtk.Box(spacing=12)
        self.kbd_preview_label = Gtk.Label(label="Keyboard Backlight Live Preview", hexpand=True, xalign=0)
        self.kbd_preview_hex = Gtk.Label(label="#00C8FF")
        hdr.append(self.kbd_preview_label)
        hdr.append(self.kbd_preview_hex)
        chassis.append(hdr)

        rows_widths = [13, 12, 11, 10]
        for count in rows_widths:
            row_box = Gtk.Box(spacing=6, homogeneous=True)
            for _ in range(count):
                key_cap = Gtk.Box()
                key_cap.add_css_class("kbd-key")
                row_box.append(key_cap)
            chassis.append(row_box)
        box.append(chassis)

        # Brightness & Color Picker
        main_group = Adw.PreferencesGroup(title="Lighting &amp; Brightness")

        row_bright = Adw.ActionRow(title="Backlight Brightness", subtitle="0% turns keyboard LEDs off")
        self.rgb_bright_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 5)
        self.rgb_bright_scale.set_size_request(240, -1)
        self.rgb_bright_scale.set_draw_value(True)
        self.rgb_bright_scale.set_value(self.config.kbd_brightness)
        self.rgb_bright_scale.connect("value-changed", self._on_kbd_brightness_changed)
        row_bright.add_suffix(self.rgb_bright_scale)
        main_group.add(row_bright)

        row_color = Adw.ActionRow(title="Primary Color", subtitle="Main static or effect color")
        rgba = Gdk.RGBA()
        r, g, b = self.config.kbd_color
        rgba.red, rgba.green, rgba.blue, rgba.alpha = r / 255.0, g / 255.0, b / 255.0, 1.0
        self.color_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.color_btn.set_rgba(rgba)
        self.color_btn.connect("notify::rgba", self._on_color_picked)
        row_color.add_suffix(self.color_btn)
        main_group.add(row_color)

        row_color2 = Adw.ActionRow(title="Secondary Color", subtitle="Used by Dual-Color Fade effect")
        rgba2 = Gdk.RGBA()
        r2, g2, b2 = self._secondary_color
        rgba2.red, rgba2.green, rgba2.blue, rgba2.alpha = r2 / 255.0, g2 / 255.0, b2 / 255.0, 1.0
        self.color_btn2 = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.color_btn2.set_rgba(rgba2)
        self.color_btn2.connect("notify::rgba", self._on_color2_picked)
        row_color2.add_suffix(self.color_btn2)
        main_group.add(row_color2)

        # Presets row
        preset_row = Adw.ActionRow(title="Quick Presets")
        swatch_box = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        for idx, (name, (pr, pg, pb)) in enumerate(RGB_PRESETS):
            sb = Gtk.Button(tooltip_text=name)
            sb.add_css_class("swatch-btn")
            sb.add_css_class(f"swatch-{idx}")
            sb.connect("clicked", self._on_preset_clicked, (pr, pg, pb), name)
            swatch_box.append(sb)
        preset_row.add_suffix(swatch_box)
        main_group.add(preset_row)
        box.append(main_group)

        # Effects
        fx_group = Adw.PreferencesGroup(
            title="Lighting Effects",
            description="Hardware EC modes, dynamic animations, and Hyprland theme sync"
        )
        fx_row = Adw.ComboRow(title="Active Effect")
        self._fx_options = [
            ("static", "Static Color"),
            ("sw_hypr", "Theme Sync (Auto-Match Wallpaper)"),
            ("music_cover", "Music: Cover Art Sync (Auto)"),
            ("music_wave", "Music: Cover Art Wave"),
            ("music_beat", "Music: Beat Pulse (Audio + Cover Art)"),
            ("music_spectrum", "Music: Spectrum Wave (Audio)"),
            ("sw_rainbow", "Smooth Rainbow Cycle"),
            ("sw_breath", "Breathing Pulse"),
            ("sw_dual", "Dual-Color Fade"),
            ("sw_aurora", "Aurora Borealis"),
            ("sw_strobe", "Cyber Pulse / Strobe"),
            ("sw_temp", "CPU Temp Reactive"),
            ("hw_7", "Hardware EC: Random"),
            ("hw_8", "Hardware EC: Breath"),
            ("hw_9", "Hardware EC: Wave"),
            ("hw_10", "Hardware EC: Flash"),
            ("hw_11", "Hardware EC: Tempo"),
        ]
        model = Gtk.StringList.new([lbl for _k, lbl in self._fx_options])
        fx_row.set_model(model)
        cur_idx = next((i for i, (k, _l) in enumerate(self._fx_options) if k == self.config.kbd_effect_mode), 0)
        fx_row.set_selected(cur_idx)
        fx_row.connect("notify::selected", self._on_effect_selected)
        self.fx_row = fx_row
        fx_group.add(fx_row)

        speed_row = Adw.ActionRow(title="Animation Speed", subtitle="Applies to software lighting effects")
        self.fx_speed_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 10, 1)
        self.fx_speed_scale.set_size_request(200, -1)
        self.fx_speed_scale.set_draw_value(True)
        self.fx_speed_scale.set_value(self._fx_speed)
        self.fx_speed_scale.connect("value-changed", lambda s: setattr(self, "_fx_speed", round(s.get_value())))
        speed_row.add_suffix(self.fx_speed_scale)
        fx_group.add(speed_row)

        self.music_row = Adw.ActionRow(
            title="Now Playing (Spotify / MPRIS)",
            subtitle="Idle — play music to activate Cover Art &amp; Audio-Reactive modes"
        )
        fx_group.add(self.music_row)
        box.append(fx_group)

        self._update_kbd_preview(r, g, b)
        return box

    # ---- Page 4: Power & Battery ----

    def _build_power_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20,
                      margin_top=22, margin_bottom=24, margin_start=24, margin_end=24)

        prof_group = Adw.PreferencesGroup(
            title="System Performance Profile",
            description="Controls Intel/EC power limits (PL1/PL2) and thermal targets."
        )
        self.power_radios: Dict[int, Gtk.CheckButton] = {}
        first_chk = None
        for mode_id, name, desc in POWER_MODES:
            row = Adw.ActionRow(title=name, subtitle=desc)
            chk = Gtk.CheckButton()
            if first_chk is not None:
                chk.set_group(first_chk)
            else:
                first_chk = chk
            if mode_id == self.config.power_mode:
                chk.set_active(True)
            chk.connect("toggled", self._on_power_radio_toggled, mode_id)
            row.add_prefix(chk)
            row.set_activatable_widget(chk)
            prof_group.add(row)
            self.power_radios[mode_id] = chk
        box.append(prof_group)

        bat_group = Adw.PreferencesGroup(
            title="FlexiCharger Battery Protection",
            description="Limit maximum charge to extend battery lifespan when plugged in."
        )
        self.bat_enable_row = Adw.SwitchRow(
            title="Enable Charge Limit",
            subtitle="Stops charging at upper threshold and resumes below start threshold"
        )
        self.bat_enable_row.set_active(self.config.bat_limit_enabled)
        self.bat_enable_row.connect("notify::active", self._on_bat_limit_changed)
        bat_group.add(self.bat_enable_row)

        self.bat_start_row = Adw.SpinRow.new_with_range(40, 95, 5)
        self.bat_start_row.set_title("Start Charging Below (%)")
        self.bat_start_row.set_value(self.config.bat_start)
        self.bat_start_row.connect("notify::value", self._on_bat_limit_changed)
        bat_group.add(self.bat_start_row)

        self.bat_stop_row = Adw.SpinRow.new_with_range(50, 100, 5)
        self.bat_stop_row.set_title("Stop Charging At (%)")
        self.bat_stop_row.set_value(self.config.bat_stop)
        self.bat_stop_row.connect("notify::value", self._on_bat_limit_changed)
        bat_group.add(self.bat_stop_row)

        bat_pre_row = Adw.ActionRow(title="Quick Charge Presets")
        b_box = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        for lbl, en, st, sp in [
            ("Full (100%)", False, 95, 100),
            ("Balanced (70–80%)", True, 70, 80),
            ("Max Life (60–75%)", True, 60, 75),
        ]:
            b = Gtk.Button(label=lbl)
            b.connect("clicked", self._on_bat_preset, en, st, sp)
            b_box.append(b)
        bat_pre_row.add_suffix(b_box)
        bat_group.add(bat_pre_row)
        box.append(bat_group)

        return box

    # ---- Page 5: System & Devices ----

    def _build_system_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20,
                      margin_top=22, margin_bottom=24, margin_start=24, margin_end=24)

        hw_group = Adw.PreferencesGroup(title="Hardware Toggles (EC)")
        status = self.backend.get_hw_status()

        self.hw_switches: Dict[str, Adw.SwitchRow] = {}
        for key, title, sub in [
            ("camera", "Integrated Webcam", "Enable or disable webcam power via EC"),
            ("touchpad", "Built-in Touchpad", "Enable or disable I2C touchpad"),
            ("bluetooth", "Bluetooth Radio", "Hardware Bluetooth toggle"),
            ("winkey", "WinKey / Super Lock", "Disable Super key during gaming"),
        ]:
            sw = Adw.SwitchRow(title=title, subtitle=sub)
            if key in status:
                sw.set_active(status[key])
            sw.connect("notify::active", self._on_hw_toggle, key)
            hw_group.add(sw)
            self.hw_switches[key] = sw
        box.append(hw_group)

        info_group = Adw.PreferencesGroup(title="Hardware &amp; Driver Information")
        for t, s in [
            ("Model", "Acer ALG AL15G-53 (Clevo CLV0001 ODM)"),
            ("BIOS", "INSYDE Corp. 1.07.01TACI1"),
            ("Kernel Driver", "acer_alg_ec (ACPI _DSM 93f224e4-fbdc-4bbf-add6-db71bdc0afad)"),
            ("Theme Sync", "Watching ~/.config/hypr/colors.conf &amp; ~/.config/gtk-4.0/noctalia.css"),
            ("BIOS Feature Flags", self.backend.get_features_hex()),
        ]:
            info_group.add(Adw.ActionRow(title=t, subtitle=s))
        box.append(info_group)
        return box

    # ---- Event Handlers ----

    def _apply_saved_config_on_start(self) -> None:
        if not self.backend.is_driver_loaded() or not self.config.restore_on_start:
            return
        self._syncing_ui = True
        self.backend.set_power_mode(self.config.power_mode)
        self.backend.set_kbd_brightness(self.config.kbd_brightness)
        if self.config.kbd_effect_mode == "static":
            self.backend.set_kbd_color(*self.config.kbd_color)
        elif self.config.kbd_effect_mode == "sw_hypr":
            r, g, b = hex_to_rgb(self._theme["primary"])
            self.backend.set_kbd_color(r, g, b)
            self._update_kbd_preview(r, g, b)
        elif self.config.kbd_effect_mode.startswith("hw_"):
            self.backend.set_kbd_hw_effect(int(self.config.kbd_effect_mode.split("_")[1]))
        if self.config.fan_mode == "manual":
            self.backend.set_fan_duty(self.config.manual_cpu_pct, self.config.manual_gpu_pct)
        elif self.config.fan_mode == "max":
            self.backend.set_fan_duty(100, 100)
        elif self.config.fan_mode == "auto":
            self.backend.set_fan_auto()
        self.backend.set_battery_limit(
            self.config.bat_limit_enabled, self.config.bat_start, self.config.bat_stop
        )
        self._syncing_ui = False

    def _on_sync_kbd_to_hypr(self, _btn: Gtk.Button) -> None:
        idx = next((i for i, (k, _l) in enumerate(self._fx_options) if k == "sw_hypr"), 1)
        self.fx_row.set_selected(idx)
        r, g, b = hex_to_rgb(self._theme["primary"])
        self.config.kbd_effect_mode = "sw_hypr"
        self.config.kbd_color = (r, g, b)
        self.config.save()
        self._update_kbd_preview(r, g, b)
        self._check_ok(self.backend.set_kbd_color(r, g, b), f"Keyboard synced to Hyprland ({self._theme['primary'].upper()})")

    def _on_ov_profile_toggled(self, btn: Gtk.ToggleButton, mode_id: int) -> None:
        if self._syncing_ui or not btn.get_active():
            return
        self._set_power_mode(mode_id)

    def _on_power_radio_toggled(self, btn: Gtk.CheckButton, mode_id: int) -> None:
        if self._syncing_ui or not btn.get_active():
            return
        self._set_power_mode(mode_id)

    def _set_power_mode(self, mode_id: int) -> None:
        self._syncing_ui = True
        if mode_id in self.ov_profile_btns:
            self.ov_profile_btns[mode_id].set_active(True)
        if mode_id in self.power_radios:
            self.power_radios[mode_id].set_active(True)
        self._syncing_ui = False

        if self._check_ok(self.backend.set_power_mode(mode_id)):
            self.config.power_mode = mode_id
            self.config.save()
            name = next((n for m, n, _ in POWER_MODES if m == mode_id), str(mode_id))
            self._toast(f"Performance profile set to {name}")

    def _on_fan_mode_btn(self, btn: Gtk.ToggleButton, key: str) -> None:
        if self._syncing_ui or not btn.get_active():
            return
        self._set_fan_mode(key)

    def _set_fan_mode(self, key: str) -> None:
        self._syncing_ui = True
        if key in self.fan_mode_btns:
            self.fan_mode_btns[key].set_active(True)
        self._syncing_ui = False

        self.config.fan_mode = key
        self.config.save()
        if key == "auto":
            self._check_ok(self.backend.set_fan_auto(), "Fans restored to Automatic (EC)")
        elif key == "max":
            self._check_ok(self.backend.set_fan_duty(100, 100), "Max Cool (100% Fans) enabled")
        elif key == "manual":
            self._check_ok(
                self.backend.set_fan_duty(self.config.manual_cpu_pct, self.config.manual_gpu_pct),
                f"Manual fans: CPU {self.config.manual_cpu_pct}%, GPU {self.config.manual_gpu_pct}%",
            )
        elif key == "curve":
            self._toast("Custom fan curve active")

    def _on_manual_fan_changed(self, _scale: Gtk.Scale) -> None:
        if self._syncing_ui:
            return
        cpu_v = round(self.cpu_fan_scale.get_value())
        gpu_v = round(self.gpu_fan_scale.get_value())
        self.config.manual_cpu_pct = cpu_v
        self.config.manual_gpu_pct = gpu_v
        if self.config.fan_mode != "manual":
            self._syncing_ui = True
            self.fan_mode_btns["manual"].set_active(True)
            self._syncing_ui = False
            self.config.fan_mode = "manual"
        self.config.save()
        self._check_ok(self.backend.set_fan_duty(cpu_v, gpu_v))

    def _on_curve_changed(self, _spin: Gtk.SpinButton) -> None:
        if self._syncing_ui:
            return
        pts = [(int(t.get_value()), int(d.get_value())) for t, d in self.curve_spins]
        self.config.curve_points = pts
        self.config.save()
        self.curve_area.queue_draw()

    def _on_kbd_brightness_changed(self, scale: Gtk.Scale) -> None:
        if self._syncing_ui:
            return
        val = round(scale.get_value())
        self._syncing_ui = True
        self.ov_kbd_scale.set_value(val)
        self.rgb_bright_scale.set_value(val)
        self._syncing_ui = False
        self.config.kbd_brightness = val
        self.config.save()
        self._check_ok(self.backend.set_kbd_brightness(val))

    def _on_color_picked(self, btn: Gtk.ColorDialogButton, _pspec: object) -> None:
        if self._syncing_ui:
            return
        rgba = btn.get_rgba()
        r, g, b = round(rgba.red * 255), round(rgba.green * 255), round(rgba.blue * 255)
        self._apply_static_color(r, g, b)

    def _on_color2_picked(self, btn: Gtk.ColorDialogButton, _pspec: object) -> None:
        if self._syncing_ui:
            return
        rgba = btn.get_rgba()
        self._secondary_color = (round(rgba.red * 255), round(rgba.green * 255), round(rgba.blue * 255))

    def _on_preset_clicked(self, _btn: Gtk.Button, rgb: Tuple[int, int, int], name: str) -> None:
        self._apply_static_color(*rgb)
        self._toast(f"Keyboard color: {name}")

    def _apply_static_color(self, r: int, g: int, b: int) -> None:
        self.config.kbd_color = (r, g, b)
        if self.config.kbd_effect_mode not in ("sw_breath", "sw_dual", "sw_strobe"):
            self.config.kbd_effect_mode = "static"
            self._syncing_ui = True
            self.fx_row.set_selected(0)
            self._syncing_ui = False
        self.config.save()
        self._update_kbd_preview(r, g, b)
        self._check_ok(self.backend.set_kbd_color(r, g, b))

    def _update_kbd_preview(self, r: int, g: int, b: int) -> None:
        css = f"""
        .kbd-chassis {{
            border-color: rgba({r},{g},{b}, 0.75);
            box-shadow: 0 0 18px rgba({r},{g},{b}, 0.25);
        }}
        .kbd-key {{
            background-color: rgba({r},{g},{b}, 0.28);
            border: 1px solid rgba({r},{g},{b}, 0.55);
        }}
        """
        self._kbd_provider.load_from_data(css.encode())
        self.kbd_preview_hex.set_text(f"#{r:02X}{g:02X}{b:02X}")

    def _on_effect_selected(self, combo: Adw.ComboRow, _pspec: object) -> None:
        if self._syncing_ui:
            return
        idx = combo.get_selected()
        key, lbl = self._fx_options[idx]
        self.config.kbd_effect_mode = key
        self.config.save()
        if key == "static":
            self.backend.set_kbd_color(*self.config.kbd_color)
            self._update_kbd_preview(*self.config.kbd_color)
        elif key == "sw_hypr":
            r, g, b = hex_to_rgb(self._theme["primary"])
            self.backend.set_kbd_color(r, g, b)
            self._update_kbd_preview(r, g, b)
            self._toast("Keyboard synced with Hyprland theme")
        elif key.startswith("hw_"):
            self._check_ok(self.backend.set_kbd_hw_effect(int(key.split("_")[1])), f"Effect: {lbl}")
        else:
            self._toast(f"Effect: {lbl}")

    def _on_bat_limit_changed(self, *_args: object) -> None:
        if self._syncing_ui:
            return
        en = self.bat_enable_row.get_active()
        st = int(self.bat_start_row.get_value())
        sp = int(self.bat_stop_row.get_value())
        if sp <= st:
            sp = min(100, st + 5)
            self._syncing_ui = True
            self.bat_stop_row.set_value(sp)
            self._syncing_ui = False
        self.config.bat_limit_enabled = en
        self.config.bat_start = st
        self.config.bat_stop = sp
        self.config.save()
        self._check_ok(self.backend.set_battery_limit(en, st, sp))

    def _on_bat_preset(self, _btn: Gtk.Button, en: bool, st: int, sp: int) -> None:
        self._syncing_ui = True
        self.bat_enable_row.set_active(en)
        self.bat_start_row.set_value(st)
        self.bat_stop_row.set_value(sp)
        self._syncing_ui = False
        self.config.bat_limit_enabled = en
        self.config.bat_start = st
        self.config.bat_stop = sp
        self.config.save()
        self._check_ok(
            self.backend.set_battery_limit(en, st, sp),
            f"Battery limit: {'Enabled ' + str(st) + '-' + str(sp) + '%' if en else 'Disabled (100%)'}",
        )

    def _on_hw_toggle(self, sw: Adw.SwitchRow, _pspec: object, name: str) -> None:
        if self._syncing_ui:
            return
        self._check_ok(self.backend.set_hw_toggle(name, sw.get_active()))

    # ---- Fast Animation & Telemetry Loop ----

    def _on_fast_tick(self) -> bool:
        self._tick_count += 1
        if self._tick_count % 10 == 0:
            t = self._refresh_telemetry()
            if t.driver_loaded and self.config.fan_mode == "curve":
                target = self.backend.interpolate_curve(
                    max(t.cpu_temp, t.gpu_temp), self.config.curve_points
                )
                self.backend.set_fan_duty(target, target)
            if hasattr(self, "curve_area"):
                self.curve_area.queue_draw()

        if self._last_telemetry.driver_loaded:
            self._step_rgb_effect()
        return True

    def _step_rgb_effect(self) -> None:
        mode = self.config.kbd_effect_mode
        playing, title, artist, pal, bass, mid, high = self.music.snapshot()
        if hasattr(self, "music_row"):
            if playing and title:
                c1 = pal[0]
                self.music_row.set_subtitle(f"Playing: {title} — {artist} • Cover #{c1[0]:02X}{c1[1]:02X}{c1[2]:02X}")
            else:
                self.music_row.set_subtitle("Paused / Idle — play music to activate Cover Art &amp; Audio-Reactive modes")

        if mode.startswith("music_"):
            if not playing:
                # Fall back smoothly to current wallpaper theme when music is paused
                r, g, b = hex_to_rgb(self._theme["primary"])
                self.backend.set_kbd_color(r, g, b)
                self._update_kbd_preview(r, g, b)
                return

            c1 = pal[0]
            c2 = pal[1] if len(pal) > 1 else c1
            step = 0.015 * self._fx_speed
            self._fx_phase = (self._fx_phase + step) % (2 * math.pi)

            if mode == "music_cover":
                r, g, b = c1
            elif mode == "music_wave":
                mix = 0.5 + 0.5 * math.sin(self._fx_phase)
                r = round(c1[0] * (1 - mix) + c2[0] * mix)
                g = round(c1[1] * (1 - mix) + c2[1] * mix)
                b = round(c1[2] * (1 - mix) + c2[2] * mix)
            elif mode == "music_beat":
                energy = max(0.18, min(1.0, bass * 1.35))
                r = round(c1[0] * energy)
                g = round(c1[1] * energy)
                b = round(c1[2] * energy)
            else:  # music_spectrum
                hue = (0.65 - bass * 0.45 + mid * 0.2 + high * 0.15) % 1.0
                val = max(0.25, min(1.0, 0.3 + (bass + mid + high) * 0.45))
                r, g, b = [round(c * 255) for c in colorsys.hsv_to_rgb(hue, 0.95, val)]

            self.backend.set_kbd_color(r, g, b)
            self._update_kbd_preview(r, g, b)
            return

        if not mode.startswith("sw_") or mode == "sw_hypr":
            return

        step = 0.012 * self._fx_speed
        self._fx_phase = (self._fx_phase + step) % (2 * math.pi)
        r, g, b = self.config.kbd_color

        if mode == "sw_rainbow":
            hue = self._fx_phase / (2 * math.pi)
            r, g, b = [round(c * 255) for c in colorsys.hsv_to_rgb(hue, 1.0, 1.0)]
        elif mode == "sw_breath":
            lvl = 0.1 + 0.9 * (0.5 + 0.5 * math.sin(self._fx_phase))
            r, g, b = round(r * lvl), round(g * lvl), round(b * lvl)
        elif mode == "sw_dual":
            mix = 0.5 + 0.5 * math.sin(self._fx_phase)
            r2, g2, b2 = self._secondary_color
            r = round(r * (1 - mix) + r2 * mix)
            g = round(g * (1 - mix) + g2 * mix)
            b = round(b * (1 - mix) + b2 * mix)
        elif mode == "sw_aurora":
            hue = 0.36 + 0.38 * (0.5 + 0.5 * math.sin(self._fx_phase))
            r, g, b = [round(c * 255) for c in colorsys.hsv_to_rgb(hue, 0.95, 1.0)]
        elif mode == "sw_strobe":
            on = math.sin(self._fx_phase * 2.5) > 0
            if not on:
                r, g, b = 0, 0, 0
        elif mode == "sw_temp":
            ratio = max(0.0, min(1.0, (self._last_telemetry.cpu_temp - 40) / 45.0))
            hue = (1.0 - ratio) * 0.62
            r, g, b = [round(c * 255) for c in colorsys.hsv_to_rgb(hue, 1.0, 1.0)]

        self.backend.set_kbd_color(r, g, b)
        self._update_kbd_preview(r, g, b)

    def _set_temp_class(self, lbl: Gtk.Label, temp: int) -> None:
        for c in ("temp-cool", "temp-warm", "temp-hot"):
            lbl.remove_css_class(c)
        if temp >= 80:
            lbl.add_css_class("temp-hot")
        elif temp >= 65:
            lbl.add_css_class("temp-warm")
        else:
            lbl.add_css_class("temp-cool")

    def _refresh_telemetry(self) -> Telemetry:
        t = self.backend.read_telemetry(poll_nvidia=True)
        self._last_telemetry = t
        if t.driver_loaded:
            self.status_badge.set_text("CLV0001 Active")
            self.status_badge.remove_css_class("error")
            self.status_badge.add_css_class("success")
        else:
            self.status_badge.set_text("Driver Missing")
            self.status_badge.remove_css_class("success")
            self.status_badge.add_css_class("error")

        self.ov_cpu_val.set_text(f"{t.cpu_temp}°C")
        self._set_temp_class(self.ov_cpu_val, t.cpu_temp)
        self.ov_cpu_sub.set_text(f"Fan: {t.cpu_rpm} RPM ({t.cpu_duty}%)")
        self.ov_cpu_bar.set_fraction(min(1.0, t.cpu_temp / 100.0))

        gpu_t_str = f"{t.gpu_temp}°C" if t.gpu_temp > 0 else "Idle"
        self.ov_gpu_val.set_text(gpu_t_str)
        self._set_temp_class(self.ov_gpu_val, t.gpu_temp)
        pwr_str = f" • {t.nv_power_w:.1f}W" if t.nv_power_w is not None else ""
        self.ov_gpu_sub.set_text(f"Fan: {t.gpu_rpm} RPM • {t.nv_state}{pwr_str}")
        self.ov_gpu_bar.set_fraction(min(1.0, t.gpu_temp / 100.0))

        self.ov_bat_val.set_text(f"{t.bat_pct}%")
        self.ov_bat_sub.set_text(f"{t.bat_status} • {t.bat_voltage_v:.2f}V • Health {t.bat_health_pct}%")
        self.ov_bat_bar.set_fraction(min(1.0, t.bat_pct / 100.0))

        self.cpu_fan_row.set_subtitle(f"Live: {t.cpu_rpm} RPM ({t.cpu_duty}%)")
        self.gpu_fan_row.set_subtitle(f"Live: {t.gpu_rpm} RPM ({t.gpu_duty}%)")
        return t


class AcerAlgApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)

    def do_activate(self) -> None:
        style_mgr = Adw.StyleManager.get_default()
        style_mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        win = self.props.active_window
        if not win:
            win = AcerAlgWindow(self)
        win.present()


def main() -> int:
    app = AcerAlgApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
