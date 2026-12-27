# Acer ALG AL15G-53 Control Center (Linux / Hyprland)

A native Linux **Control Center** and **ACPI kernel driver** for the **Acer ALG AL15G-53** (Clevo `CLV0001` ODM chassis), built with **GTK4 + Libadwaita** and tailored for **Arch / CachyOS + Hyprland**.

---

## Features

### Fans & Cooling
- **Live Telemetry:** Real-time CPU & GPU temperatures, fan RPMs, duty percentages, and NVIDIA RTX 3050 state (`nvidia-smi` + `D3cold` aware so it does not wake an idle dGPU).
- **4 Cooling Modes:**
  - **Auto (EC):** Native firmware fan curve.
  - **Manual Fixed:** Independent CPU and GPU fan duty sliders (`0–100%`).
  - **Custom Fan Curve:** Interactive 4-point temperature-to-duty curve with a live Cairo graph and background `systemd --user` daemon.
  - **Max Cool:** Instant `100%` turbo cooling for both fans.
- **Fail-safe:** Unloading the kernel driver automatically restores EC automatic fan control.

### Keyboard RGB & Effects
- **Full 24-bit Color Picker** + **10 Quick Presets** + **Brightness Slider (`0–100%`)**.
- **Visual Keyboard Preview:** Live glowing keycap preview inside the app.
- **Software Effects** (with adjustable **Animation Speed `1–10`** & **Secondary Color**):
  - `Static Color`
  - `Hyprland Theme Sync` (auto-matches your live wallpaper/theme accent)
  - `Smooth Rainbow Cycle`
  - `Breathing Pulse`
  - `Dual-Color Fade`
  - `Aurora Borealis`
  - `Cyber Pulse / Strobe`
  - `CPU Temp Reactive`
- **Hardware EC Effects:** `Random`, `Breath`, `Wave`, `Flash`, `Tempo`.

### Power & Battery
- **Performance Profiles:** `Quiet`, `Balanced`, `Performance`, and `Power Saver` (switches firmware PL1/PL2 thermal profiles).
- **FlexiCharger Battery Protection:** Enable charge limits with presets (`Full 100%`, `Balanced 70–80%`, `Max Life 60–75%`) or custom start/stop thresholds, plus live battery health & voltage telemetry.

### System & Hyprland Integration
- **Live Hyprland / Noctalia Theme Sync:** Watches `~/.config/hypr/colors.conf` and `~/.config/gtk-4.0/noctalia.css` via `Gio.FileMonitor` so the app's accent, background, and card colors update live whenever your wallpaper/theme changes.
- **Hardware EC Toggles:** Integrated Webcam, Built-in Touchpad, Bluetooth Radio, and WinKey/Super Lock.
- **Standard Linux `hwmon`:** Exposes CPU/GPU temps and fan RPMs to `sensors` and status bars (Waybar, etc.).

---

## How It Was Made (Architecture)

1. **Hardware Discovery & DSDT Analysis:**
   - Although branded as Acer, the AL15G-53 uses a **Clevo ODM motherboard** (`PCI SUBSYS 1558:A554`) and exposes **`ACPI\CLV0001`** (`\_SB.DCHU`) rather than standard `acer_wmi` or `CLEVO_GET` WMI classes.
   - Decompiling the machine's live ACPI `DSDT` revealed the exact `_DSM` interface on `CLV0001` (UUID `93f224e4-fbdc-4bbf-add6-db71bdc0afad`) and its `GCMD` (read) / `SCMD` (write) handlers:
     - `0x64` / `0x6E` / `0x70`: CPU & GPU temperatures, fan duty, and raw tachometer RPMs.
     - `0x68` / `0x69`: Manual fan duty control and EC auto-fan restore.
     - `0x67`: Keyboard backlight power, brightness, `0xCA` multi-zone RGB, and `0xC4` hardware effects.
     - `0x79`: Firmware performance/power profiles (`0xD7`) and WinKey lock.
     - `0x76` / `0x77`: FlexiCharger battery start/stop charge thresholds (`0xCB`).
     - `0x20` / `0x21` / `0x22`: Hardware camera, Bluetooth, and touchpad toggles.

2. **Kernel Driver (`driver/acer_alg_ec.c`):**
   - A lightweight Linux `platform_driver` binding to `ACPI\CLV0001`, serializing `_DSM` calls with a mutex and exposing clean sysfs + `hwmon` interfaces.
   - A `udev` rule (`/etc/udev/rules.d/99-acer-alg.rules`) grants `wheel` group write access so the GUI runs completely unprivileged on Wayland.

3. **Desktop UI & Daemon (`main.py`, `alg_backend.py`, `alg_daemon.py`):**
   - Built with Python **PyGObject (`Gtk 4.0` + `Adw 1`)** for native Wayland/Hyprland rendering.
   - `alg_daemon.py` runs via `systemd --user` to restore saved profiles on login and maintain custom fan curves even when the window is closed.

---

## Installation (Arch / CachyOS / Linux)

### Prerequisites
- Linux kernel headers matching your running kernel (e.g. `linux-cachyos-headers` or `linux-headers`)
- `python`, `python-gobject`, `gtk4`, `libadwaita`, `make` (`clang` + `lld` if using a Clang-built kernel like CachyOS, or `gcc`)
- Your user in the `wheel` group

### Install
```bash
git clone https://github.com/singhalsparsh/acer-alg-al15g-53.git
cd acer-alg-al15g-53
chmod +x install.sh uninstall.sh
./install.sh
```

The installer automatically detects whether your kernel was built with Clang (`LLVM=1`) or GCC, compiles and installs `acer_alg_ec`, sets up `udev` permissions, copies the app to `/opt/acer-alg-control`, and enables the background daemon + desktop launcher.

### Uninstall
```bash
./uninstall.sh
```

---

## License
Kernel driver (`driver/acer_alg_ec.c`) is licensed under **GPL-2.0-only**. Userspace application is licensed under **MIT**.
