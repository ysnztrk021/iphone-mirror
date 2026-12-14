#!/usr/bin/env bash
set -Eeuo pipefail
# Run from the sanitized release checkout, not the live project.
ROOT=$(pwd -P)
[[ $(uname -m) == x86_64 ]] || { echo 'x86_64 only'; exit 1; }
[[ $EUID != 0 ]] || { echo 'Build as a normal user'; exit 1; }
for f in install.sh uninstall.sh configure-devices.py app/session_manager.py app/setup_window.py control/mirror_touch.py app/assets/iphone-mirroring.svg deployment/patches/uxplay-commit.txt deployment/patches/uxplay-custom.patch; do
  [[ -f $f ]] || { echo "Missing $f: run in iphone-mirror-release"; exit 1; }
done
for c in git cmake ninja python curl rsvg-convert; do command -v "$c" >/dev/null || { echo "Missing build tool: $c"; exit 1; }; done
[[ -d licenses ]] || { echo 'Missing upstream license notices; review release export'; exit 1; }
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
app="$work/iPhone-Mirroring.AppDir"
payload="$app/payload"
mkdir -p "$payload" "$ROOT/dist"
for f in app control deployment licenses README.md install.sh uninstall.sh configure-devices.py; do cp -a -- "$ROOT/$f" "$payload/"; done
# Rebuild from the exact published revision and patch, not a stale local binary.
commit=$(tr -d '[:space:]' < deployment/patches/uxplay-commit.txt)
[[ $commit =~ ^[0-9a-fA-F]{40}$ ]] || exit 1
src="$work/uxplay"
git clone https://github.com/FDH2/UxPlay.git "$src"
git -C "$src" checkout --detach "$commit"
git -C "$src" apply --check "$ROOT/deployment/patches/uxplay-custom.patch"
git -C "$src" apply "$ROOT/deployment/patches/uxplay-custom.patch"
cmake -S "$src" -B "$src/build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DNO_MARCH_NATIVE=ON
cmake --build "$src/build" --parallel "$(nproc)"
mkdir -p "$payload/references/uxplay-clean/build"
install -m 755 "$src/build/uxplay" "$payload/references/uxplay-clean/build/uxplay"
# Keep matching UxPlay source with the distribution, including modifications.
mkdir -p "$payload/sources"
tar -C "$src" --exclude=.git --exclude=build -czf "$payload/sources/uxplay-source.tar.gz" .
python - "$payload/install.sh" <<'PY'
import sys
from pathlib import Path
p=Path(sys.argv[1]); s=p.read_text()
a=s.index('commit=$(tr '); b=s.index('/usr/bin/python -m py_compile',a)
s=s[:a]+'''[[ -x "$ROOT/references/uxplay-clean/build/uxplay" ]] || { echo 'Bundled UxPlay is missing'; exit 1; }
libs=$(ldd "$ROOT/references/uxplay-clean/build/uxplay")
if grep -q 'not found' <<< "$libs"; then
  echo 'Bundled UxPlay has missing shared libraries'; exit 1
fi
'''+s[b:]
s=s.replace('base-devel git cmake ninja pkgconf ', '')
p.write_text(s)
PY
cat > "$app/AppRun" <<'RUN'
#!/usr/bin/env bash
set -Eeuo pipefail
[[ $EUID != 0 ]] || { echo 'Run as your desktop user, not root'; exit 1; }
HERE=$(cd -- "$(dirname -- "$0")" && pwd -P)
DEST="$HOME/.local/share/iphone-mirror-appimage"
STATE="$HOME/.local/state/iphone-mirror"
mkdir -p "$STATE"
chmod 700 "$STATE"
LOG="$STATE/setup.log"
if [[ ! -t 0 ]]; then
  for term in konsole kitty alacritty xterm; do
    if command -v "$term" >/dev/null && [[ -n ${APPIMAGE:-} ]]; then
      exec "$term" -e "$APPIMAGE" "$@"
    fi
  done
  echo 'Open this AppImage in a terminal.' >&2; exit 1
fi
exec > >(tee -a "$LOG") 2>&1
fail() {
  local rc=$?
  trap - ERR
  echo "Setup or startup failed (code $rc). Diagnostic log: $LOG"
  systemctl --user status iphone-mirroring.service --no-pager -l || true
  journalctl --user -u iphone-mirroring.service -n 40 --no-pager || true
  systemctl status iphone-mirror-hid.service bluetooth.service avahi-daemon.service --no-pager -l || true
  read -r -p 'Press Enter to close...' || true
  exit "$rc"
}
trap fail ERR
import_session() {
  for key in DISPLAY WAYLAND_DISPLAY XDG_CURRENT_DESKTOP HYPRLAND_INSTANCE_SIGNATURE XAUTHORITY; do
    if [[ -v $key ]]; then systemctl --user import-environment "$key"; fi
  done
}
check_receiver() {
  local i pid child exe logs
  systemctl --user reset-failed iphone-mirroring.service 2>/dev/null || true
  systemctl --user start iphone-mirroring.service
  for i in {1..20}; do
    sleep 1
    pid=$(systemctl --user show -p MainPID --value iphone-mirroring.service)
    [[ "$pid" =~ ^[1-9][0-9]*$ ]] || continue
    systemctl --user is-active --quiet iphone-mirroring.service || continue
    logs=$(journalctl --user -u iphone-mirroring.service "_PID=$pid" -b --no-pager -o cat 2>/dev/null || true)
    if [[ "$logs" != *"advertised AirPlay service"* ]]; then continue; fi
    # Compare executable paths rather than the process display name or one fixed port.
    for child in $(ps -o pid= --ppid "$pid"); do
      exe=$(readlink "/proc/$child/exe" 2>/dev/null || true)
      if [[ "$exe" == "$DEST/references/uxplay-clean/build/uxplay" ]]; then
        sleep 1
        if systemctl --user is-active --quiet iphone-mirroring.service &&
           [[ "$(systemctl --user show -p MainPID --value iphone-mirroring.service)" == "$pid" ]] &&
           [[ "$(readlink "/proc/$child/exe" 2>/dev/null || true)" == "$exe" ]]; then
          return 0
        fi
      fi
    done
  done
  echo 'Could not verify AirPlay advertisement and receiver process; consult logs.'
  return 1
}
start_all() {
  import_session
  local svc
  for svc in bluetooth.service avahi-daemon.service iphone-mirror-hid.service; do
    if ! systemctl is-active --quiet "$svc"; then
      sudo systemctl reset-failed "$svc" || true
      sudo systemctl start "$svc"
    fi
  done
  for svc in bluetooth.service avahi-daemon.service iphone-mirror-hid.service; do
    systemctl is-active --quiet "$svc"
  done
  check_receiver
}
if [[ ${1:-} == --uninstall ]]; then exec bash "$DEST/uninstall.sh"; fi
if [[ -f "$DEST/.appimage-setup-complete" ]] || [[ -f "$DEST/install.sh" && -f /opt/iphone-mirror/.release-kit-installed && -f "$HOME/.config/systemd/user/iphone-mirroring.service" ]]; then
  grep -Fq "$DEST/app/session_manager.py" "$HOME/.config/systemd/user/iphone-mirroring.service"
  # Refresh all user-space runtime files when a new image is opened.
  if ! diff -qr --exclude=__pycache__ "$HERE/payload/app" "$DEST/app" >/dev/null ||
     ! cmp -s "$HERE/payload/control/mirror_touch.py" "$DEST/control/mirror_touch.py" ||
     ! cmp -s "$HERE/payload/references/uxplay-clean/build/uxplay" "$DEST/references/uxplay-clean/build/uxplay"; then
    /usr/bin/python -m py_compile "$DEST/app/session_manager.py"
    backup=$(mktemp -d "$STATE/update.XXXXXXXX")
    cp -a "$DEST/app" "$DEST/control" "$DEST/references" "$backup/"
    systemctl --user stop iphone-mirroring.service
    cp -a "$HERE/payload/app/." "$DEST/app/"
    chmod -R u+rwX "$DEST/app"
    cp -a "$HERE/payload/control/." "$DEST/control/"
    chmod -R u+rwX "$DEST/control"
    install -m 755 "$HERE/payload/references/uxplay-clean/build/uxplay" "$DEST/references/uxplay-clean/build/uxplay.new"
    mv -f "$DEST/references/uxplay-clean/build/uxplay.new" "$DEST/references/uxplay-clean/build/uxplay"
    cp "$HERE/payload/configure-devices.py" "$DEST/configure-devices.py"
    if ! /usr/bin/python -m py_compile "$DEST/app/"*.py "$DEST/control/mirror_touch.py"; then
      cp -a "$backup/app/." "$DEST/app/"
      cp -a "$backup/control/." "$DEST/control/"
      cp -a "$backup/references/." "$DEST/references/"
      systemctl --user start iphone-mirroring.service
      exit 1
    fi
  fi
  sed -i 's/^WorkingDirectory="\(.*\)"$/WorkingDirectory=\1/' "$HOME/.config/systemd/user/iphone-mirroring.service"
  systemctl --user daemon-reload

  start_all
  touch "$DEST/.appimage-setup-complete"
else
  # A previous attempt can leave the extracted payload but no installed services.
  # Never overwrite an unrelated system installation or a different checkout.
  for existing in /opt/iphone-mirror /etc/systemd/system/iphone-mirror-hid.service /etc/systemd/system/bluetooth.service.d/iphone-mirror.conf "$HOME/.config/systemd/user/iphone-mirroring.service" "$HOME/.local/share/applications/iphone-mirroring.desktop" "$HOME/.config/autostart/iphone-mirroring.desktop"; do
    if [[ -e "$existing" || -L "$existing" ]]; then
      echo "Existing system installation or launcher: $existing. Refusing to overwrite."
      read -r -p 'Press Enter to close...' || true
      exit 1
    fi
  done
  if [[ -e "$DEST" || -L "$DEST" ]]; then
    [[ -d "$DEST" && ! -L "$DEST" && -O "$DEST" && -f "$DEST/install.sh" && -f "$DEST/app/session_manager.py" ]] || { echo "Unrecognized directory: $DEST"; exit 1; }
    backup=$(mktemp -d "$DEST.incomplete.XXXXXXXX")
    mv -- "$DEST" "$backup/payload"
    echo "Recovered interrupted setup; previous files retained in $backup"
  fi
  mkdir -p "$(dirname "$DEST")"
  cp -a "$HERE/payload" "$DEST"
  chmod -R u+rwX "$DEST"
  if ! bash "$DEST/install.sh"; then
    echo "Installation failed. See the messages above and $LOG."
    if [[ ! -e /opt/iphone-mirror && ! -e /etc/systemd/system/iphone-mirror-hid.service && ! -e "$HOME/.config/systemd/user/iphone-mirroring.service" ]]; then
      backup=$(mktemp -d "$DEST.incomplete.XXXXXXXX")
      mv -- "$DEST" "$backup/payload"
      echo "No system deployment found; you can launch this AppImage again to retry."
    fi
    read -r -p 'Press Enter to close...' || true
    exit 1
  fi
  if [[ ! -f /opt/iphone-mirror/.release-kit-installed ]]; then
    echo 'Installation cancelled or stopped before system setup.'
    mv "$DEST" "$DEST.incomplete.$(date +%s)"
    exit 1
  fi
  start_all
  touch "$DEST/.appimage-setup-complete"
fi
echo 'AirPlay and Bluetooth services are running.'
echo 'On your iPhone or iPad, open Screen Mirroring and select iPhone Mirror.'
echo 'The PIN appears below when your device connects.'
echo "Opening device setup…"
exec /usr/bin/python "$DEST/app/setup_window.py"

RUN
chmod +x "$app/AppRun"
cat > "$app/iphone-mirroring.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=iPhone Mirroring
Exec=AppRun
Icon=iphone-mirroring
Terminal=true
Categories=Utility;Network;
DESKTOP
rsvg-convert -w 256 -h 256 "$payload/app/assets/iphone-mirroring.svg" -o "$app/iphone-mirroring.png"
ln -s iphone-mirroring.png "$app/.DirIcon"
# Use a separately downloaded official appimagetool, supplied as argument.
tool=${1:?Usage: bash build-appimage.sh /path/to/appimagetool-x86_64.AppImage}
[[ -x $tool ]] || { echo 'appimagetool must be executable'; exit 1; }
ARCH=x86_64 "$tool" --appimage-extract-and-run "$app" "$ROOT/dist/iPhone-Mirroring-x86_64.AppImage"
sha256sum dist/iPhone-Mirroring-x86_64.AppImage > dist/iPhone-Mirroring-x86_64.AppImage.sha256
printf '\nBuilt: %s/dist/iPhone-Mirroring-x86_64.AppImage\n' "$ROOT"
