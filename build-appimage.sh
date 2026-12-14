#!/usr/bin/env bash
set -Eeuo pipefail
# Run from the sanitized release checkout, not the live project.
ROOT=$(pwd -P)
[[ $(uname -m) == x86_64 ]] || { echo 'x86_64 only'; exit 1; }
[[ $EUID != 0 ]] || { echo 'Build as a normal user'; exit 1; }
for f in install.sh uninstall.sh configure-devices.py app/session_manager.py control/mirror_touch.py app/assets/iphone-mirroring.svg deployment/patches/uxplay-commit.txt deployment/patches/uxplay-custom.patch; do
  [[ -f $f ]] || { echo "Missing $f: run in iphone-mirror-release"; exit 1; }
done
for c in git cmake ninja python curl; do command -v "$c" >/dev/null || { echo "Missing build tool: $c"; exit 1; }; done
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
cmake -S "$src" -B "$src/build" -G Ninja -DCMAKE_BUILD_TYPE=Release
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
if ldd "$ROOT/references/uxplay-clean/build/uxplay" | grep -q 'not found'; then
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
if [[ ${1:-} == --configure ]]; then
  exec /usr/bin/python "$DEST/configure-devices.py"
fi
if [[ ${1:-} == --uninstall ]]; then
  exec bash "$DEST/uninstall.sh"
fi
if [[ -f "$DEST/.appimage-setup-complete" ]]; then
  for key in DISPLAY WAYLAND_DISPLAY XDG_CURRENT_DESKTOP HYPRLAND_INSTANCE_SIGNATURE XAUTHORITY; do
    if [[ -v $key ]]; then systemctl --user import-environment "$key"; fi
  done
  exec systemctl --user start iphone-mirroring.service
fi
# First run needs an interactive terminal for sudo and pairing instructions.
if [[ ! -t 0 ]]; then
  if [[ -n ${APPIMAGE:-} ]]; then
    for term in konsole kitty alacritty xterm; do
      if command -v "$term" >/dev/null; then exec "$term" -e "$APPIMAGE" --setup; fi
    done
  fi
  echo 'First launch: run this AppImage in a terminal.' >&2; exit 1
fi
[[ ! -e /opt/iphone-mirror && ! -e "$DEST" && ! -e "$HOME/.config/systemd/user/iphone-mirroring.service" ]] || { echo 'Existing or incomplete installation; refusing to overwrite it.'; exit 1; }
mkdir -p "$(dirname "$DEST")"
cp -a "$HERE/payload" "$DEST"
# AppImage filesystem is read-only and temporary; services must use persistent files.
chmod -R u+rwX "$DEST"
if ! bash "$DEST/install.sh"; then
  echo "Setup failed. Inspect $DEST; do not delete an existing system installation."
  exit 1
fi
# The existing installer can return success when the user cancels.
[[ -f /opt/iphone-mirror/.release-kit-installed && -f "$HOME/.config/systemd/user/iphone-mirroring.service" ]] || { echo 'Setup cancelled or incomplete.'; exit 1; }
touch "$DEST/.appimage-setup-complete"
echo 'Setup complete. Pair devices and configure routing using the README.'
echo "Configure later: $APPIMAGE --configure"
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
cp "$payload/app/assets/iphone-mirroring.svg" "$app/iphone-mirroring.svg"
ln -s iphone-mirroring.svg "$app/.DirIcon"
# Use a separately downloaded official appimagetool, supplied as argument.
tool=${1:?Usage: bash build-appimage.sh /path/to/appimagetool-x86_64.AppImage}
[[ -x $tool ]] || { echo 'appimagetool must be executable'; exit 1; }
ARCH=x86_64 "$tool" --appimage-extract-and-run "$app" "$ROOT/dist/iPhone-Mirroring-x86_64.AppImage"
sha256sum dist/iPhone-Mirroring-x86_64.AppImage > dist/iPhone-Mirroring-x86_64.AppImage.sha256
printf '\nBuilt: %s/dist/iPhone-Mirroring-x86_64.AppImage\n' "$ROOT"
