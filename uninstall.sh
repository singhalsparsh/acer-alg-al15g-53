#!/usr/bin/env bash
set -euo pipefail

echo "==> Uninstalling Acer ALG AL15G-53 Control Center..."

systemctl --user disable --now acer-alg-daemon.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/acer-alg-daemon.service"
rm -f "$HOME/.local/share/applications/acer-alg-control.desktop"
systemctl --user daemon-reload 2>/dev/null || true

sudo rmmod acer_alg_ec 2>/dev/null || true
sudo rm -f /etc/modules-load.d/acer_alg_ec.conf
sudo rm -f /etc/udev/rules.d/99-acer-alg.rules
sudo udevadm control --reload-rules
sudo rm -f "/lib/modules/$(uname -r)/updates/acer_alg_ec.ko"*
sudo depmod -a
sudo rm -rf /usr/src/acer_alg_ec-1.0 /opt/acer-alg-control

echo "==> Uninstalled cleanly. Automatic EC fan control has been restored."
