#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="/opt/acer-alg-control"
SRC_DIR="/usr/src/acer_alg_ec-1.0"
KVER="$(uname -r)"
KBUILD="/lib/modules/${KVER}/build"

echo "==> Installing Acer ALG AL15G-53 Control Center..."

if [[ ! -d "$KBUILD" ]]; then
    echo "Error: Kernel headers not found at $KBUILD"
    echo "Install your kernel headers first (e.g., sudo pacman -S linux-cachyos-headers or linux-headers)."
    exit 1
fi

# Auto-detect whether the running kernel was built with Clang/LLVM (e.g. CachyOS) or GCC
MAKE_FLAGS=()
if grep -qi "clang" /proc/version 2>/dev/null; then
    echo "==> Detected Clang-built kernel; building module with LLVM=1"
    MAKE_FLAGS+=(LLVM=1)
fi

echo "==> Building & installing acer_alg_ec kernel module..."
sudo mkdir -p "$SRC_DIR"
sudo cp "$REPO_DIR/driver/acer_alg_ec.c" "$REPO_DIR/driver/Makefile" "$SRC_DIR/"
sudo make -C "$KBUILD" M="$SRC_DIR" "${MAKE_FLAGS[@]}" modules
sudo make -C "$KBUILD" M="$SRC_DIR" "${MAKE_FLAGS[@]}" modules_install
sudo depmod -a

echo "==> Enabling auto-load on boot..."
echo "acer_alg_ec" | sudo tee /etc/modules-load.d/acer_alg_ec.conf >/dev/null

echo "==> Installing udev rule for non-root wheel group access..."
sudo tee /etc/udev/rules.d/99-acer-alg.rules >/dev/null << 'EOF'
ACTION=="add|change", SUBSYSTEM=="platform", KERNEL=="CLV0001:00", RUN+="/bin/chgrp wheel /sys%p/fan_auto /sys%p/fan_duty /sys%p/kbd_color /sys%p/kbd_zone /sys%p/kbd_brightness /sys%p/kbd_effect /sys%p/power_mode /sys%p/battery_limit /sys%p/hw_toggle", RUN+="/bin/chmod 0664 /sys%p/fan_auto /sys%p/fan_duty /sys%p/kbd_color /sys%p/kbd_zone /sys%p/kbd_brightness /sys%p/kbd_effect /sys%p/power_mode /sys%p/battery_limit /sys%p/hw_toggle"
EOF
sudo udevadm control --reload-rules
sudo modprobe acer_alg_ec || true
sudo udevadm trigger /sys/bus/platform/devices/CLV0001:00 || true

echo "==> Installing application files to $APP_DIR..."
sudo mkdir -p "$APP_DIR"
sudo cp "$REPO_DIR/main.py" "$REPO_DIR/alg_backend.py" "$REPO_DIR/alg_daemon.py" "$REPO_DIR/alg_music_theme.py" "$APP_DIR/"
sudo chmod 0755 "$APP_DIR/main.py" "$APP_DIR/alg_daemon.py"
sudo chmod 0644 "$APP_DIR/alg_backend.py" "$APP_DIR/alg_music_theme.py"

echo "==> Installing desktop entry & systemd user daemon..."
mkdir -p "$HOME/.local/share/applications" "$HOME/.config/systemd/user"
cat > "$HOME/.local/share/applications/acer-alg-control.desktop" << EOF
[Desktop Entry]
Type=Application
Name=Acer ALG Control Center
Comment=Fan, RGB Keyboard, Power & Battery Control for Acer ALG AL15G-53
Exec=python3 $APP_DIR/main.py
Icon=preferences-system
Terminal=false
Categories=System;Settings;Utility;
Keywords=acer;alg;fan;rgb;keyboard;power;battery;
EOF

cat > "$HOME/.config/systemd/user/acer-alg-daemon.service" << EOF
[Unit]
Description=Acer ALG AL15G-53 Control Center Background Daemon
After=graphical-session.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 $APP_DIR/alg_daemon.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now acer-alg-daemon.service

echo "==> Done! Launch 'Acer ALG Control Center' from your app launcher or run: python3 $APP_DIR/main.py"
