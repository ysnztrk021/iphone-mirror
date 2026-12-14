#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
ROOT="$PWD"
[[ $EUID != 0 ]] || { echo 'Run as your normal desktop user, not sudo.'; exit 1; }
command -v pacman >/dev/null || { echo 'This installer targets Arch Linux / CachyOS.'; exit 1; }
[[ "$ROOT" != *$'\n'* && "$ROOT" != *'%'* && "$ROOT" != *'"'* && "$ROOT" != *'\'* ]] || { echo 'Unsupported checkout path.'; exit 1; }
for f in app/session_manager.py control/mirror_touch.py deployment/hid/control/mirror_touch.py deployment/hid/control/touch_descriptor.bin deployment/hid/references/iconnect/input/btkbd_server.py deployment/hid/references/iconnect/input/hid_descriptor.py deployment/hid/references/iconnect/input/sdp_record.xml.tmpl deployment/patches/uxplay-commit.txt deployment/patches/uxplay-custom.patch configure-devices.py; do
  [[ -f $f ]] || { echo "Missing release file: $f"; exit 1; }
done
# Never install the maintainer's personal device mappings on a new computer.
grep -Fq 'devices.json' deployment/hid/control/mirror_touch.py && grep -Fq 'devices.json' app/session_manager.py || { echo 'Release sources have not been generalized. Contact maintainer.'; exit 1; }
[[ $(stat -c %s deployment/hid/control/touch_descriptor.bin) == 184 ]] || { echo 'Unexpected HID descriptor size.'; exit 1; }
[[ ! -e /opt/iphone-mirror && ! -e /etc/systemd/system/iphone-mirror-hid.service && ! -e "$HOME/.config/systemd/user/iphone-mirroring.service" ]] || { echo 'Existing installation found. Refusing to overwrite it. Use a clean test machine.'; exit 1; }
for f in "$HOME/.local/share/applications/iphone-mirroring.desktop" "$HOME/.config/autostart/iphone-mirroring.desktop" "$HOME/.config/iphone-mirror/devices.json"; do
  [[ ! -e "$f" ]] || { echo "Existing file: $f; refusing to overwrite."; exit 1; }
done
if [[ -d /etc/systemd/system/bluetooth.service.d ]] && find /etc/systemd/system/bluetooth.service.d -type f -print -quit | grep -q .; then
  echo 'Existing Bluetooth service overrides found. Review them before installation.'; exit 1
fi
cat <<'EOF'
This installs a patched AirPlay receiver and a privileged Bluetooth HID service.
It will disable the BlueZ input plugin and restart Bluetooth. Ordinary Bluetooth
keyboards/mice may stop working. Keep a wired keyboard or touchpad available.
The script does not change firewall rules or enable discoverability automatically.
EOF
read -r -p 'Continue? [y/N] ' answer
[[ "$answer" =~ ^[Yy]$ ]] || exit 0
sudo -v
# Avoid partial Arch upgrades: use the normal full system upgrade transaction.
sudo pacman -Syu --needed base-devel git cmake ninja pkgconf openssl libplist avahi libx11 gstreamer gst-plugins-base gst-plugins-base-libs gst-plugins-good gst-plugins-bad gst-libav gst-python python python-pyqt6 python-gobject python-dbus python-evdev bluez bluez-utils qt6-base xorg-xwayland desktop-file-utils
for plugin in fdkaacdec avdec_h264 pulsesink rtph264depay appsink; do
  gst-inspect-1.0 "$plugin" >/dev/null || { echo "Missing GStreamer element: $plugin"; exit 1; }
done
/usr/bin/python -c 'import dbus,gi,evdev; from PyQt6 import QtWidgets; gi.require_version("Gst","1.0"); gi.require_version("GstVideo","1.0"); from gi.repository import Gst,GstVideo'
commit=$(tr -d '[:space:]' < deployment/patches/uxplay-commit.txt)
[[ "$commit" =~ ^[a-fA-F0-9]{40}$ ]] || { echo 'Invalid UxPlay revision.'; exit 1; }
mkdir -p references
src="$ROOT/references/uxplay-clean"
[[ ! -e "$src" ]] || { echo 'Existing UxPlay checkout found; use a clean clone.'; exit 1; }
git clone https://github.com/FDH2/UxPlay.git "$src"
git -C "$src" checkout --detach "$commit"
if [[ -s deployment/patches/uxplay-custom.patch ]]; then
  git -C "$src" apply --check "$ROOT/deployment/patches/uxplay-custom.patch"
  git -C "$src" apply "$ROOT/deployment/patches/uxplay-custom.patch"
fi
cmake -S "$src" -B "$src/build" -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build "$src/build" --parallel "$(nproc)"
[[ -x "$src/build/uxplay" ]]
/usr/bin/python -m py_compile app/session_manager.py control/mirror_touch.py deployment/hid/control/mirror_touch.py
# Install only known runtime files, with root ownership. Never run the GUI as root.
sudo install -d -m 755 /opt/iphone-mirror/control /opt/iphone-mirror/references/iconnect/input
sudo install -m 644 deployment/hid/control/{mirror_touch.py,touch_descriptor.bin} /opt/iphone-mirror/control/
sudo install -m 644 deployment/hid/references/iconnect/input/{btkbd_server.py,hid_descriptor.py,sdp_record.xml.tmpl} /opt/iphone-mirror/references/iconnect/input/
sudo install -m 644 /dev/null /opt/iphone-mirror/.release-kit-installed
sudo install -m 600 /dev/null /opt/iphone-mirror/devices.json
printf '{}\n' | sudo tee /opt/iphone-mirror/devices.json >/dev/null
sudo install -d /etc/systemd/system/bluetooth.service.d
printf '[Service]\nExecStart=\nExecStart=/usr/lib/bluetooth/bluetoothd --noplugin=input\n' | sudo tee /etc/systemd/system/bluetooth.service.d/iphone-mirror.conf >/dev/null
sudo tee /etc/systemd/system/iphone-mirror-hid.service >/dev/null <<EOF
[Unit]
Description=iPhone Mirroring Bluetooth HID
After=bluetooth.service
Requires=bluetooth.service
[Service]
Type=simple
Environment=SUDO_UID=$(id -u)
ExecStart=/usr/bin/python -I -u /opt/iphone-mirror/control/mirror_touch.py server
Restart=on-failure
RestartSec=3
ProtectSystem=strict
ProtectHome=true
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
EOF
mkdir -p "$HOME/.config/systemd/user" "$HOME/.local/share/applications" "$HOME/.config/autostart"
cat > "$HOME/.config/systemd/user/iphone-mirroring.service" <<EOF
[Unit]
Description=iPhone Mirroring
After=graphical-session.target
PartOf=graphical-session.target
[Service]
Type=simple
WorkingDirectory="$ROOT"
ExecStart=/usr/bin/python -u "$ROOT/app/session_manager.py"
Restart=on-failure
RestartSec=3
EOF
cat > "$HOME/.local/share/applications/iphone-mirroring.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=iPhone Mirroring
Comment=Wireless AirPlay mirroring for iPhone and iPad
Exec=systemctl --user start iphone-mirroring.service
Icon=$ROOT/app/assets/iphone-mirroring.svg
Terminal=false
Categories=Utility;Network;
StartupWMClass=iPhone Mirroring
EOF
cp "$HOME/.local/share/applications/iphone-mirroring.desktop" "$HOME/.config/autostart/iphone-mirroring.desktop"
sudo systemctl daemon-reload
sudo systemctl enable --now avahi-daemon.service
sudo systemctl enable bluetooth.service
sudo systemctl restart bluetooth.service
sudo systemctl enable --now iphone-mirror-hid.service
systemctl --user daemon-reload
# Import only graphical session variables, not the whole shell environment.
for key in DISPLAY WAYLAND_DISPLAY XDG_CURRENT_DESKTOP HYPRLAND_INSTANCE_SIGNATURE XAUTHORITY; do
  if [[ -v $key ]]; then systemctl --user import-environment "$key"; fi
done
systemctl --user start iphone-mirroring.service
printf '\nInstalled in video-only mode. See README for pairing and device routing.\n'
printf 'PIN log: journalctl --user -u iphone-mirroring.service -f\n'
printf 'To enable touch/keyboard: python configure-devices.py\n'
