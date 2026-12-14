#!/usr/bin/env bash
set -Eeuo pipefail
[[ $EUID != 0 ]] || { echo 'Run as the original desktop user.'; exit 1; }
[[ -f /opt/iphone-mirror/.release-kit-installed ]] || { echo 'Not an installation managed by this installer. Refusing to remove it.'; exit 1; }
read -r -p 'Remove mirroring services and restore the standard BlueZ input plugin? [y/N] ' a
[[ "$a" =~ ^[Yy]$ ]] || exit 0
systemctl --user stop iphone-mirroring.service || true
sudo systemctl disable --now iphone-mirror-hid.service
rm -f "$HOME/.config/systemd/user/iphone-mirroring.service" "$HOME/.local/share/applications/iphone-mirroring.desktop" "$HOME/.config/autostart/iphone-mirroring.desktop"
sudo rm -f /etc/systemd/system/iphone-mirror-hid.service /etc/systemd/system/bluetooth.service.d/iphone-mirror.conf
sudo rm -rf -- /opt/iphone-mirror
sudo systemctl daemon-reload
systemctl --user daemon-reload
sudo systemctl restart bluetooth.service
printf 'Removed application services. Source checkout, packages and local device configuration were retained.\n'
