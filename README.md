<div align="center">

# iPhone Mirroring for Linux

**Your iPhone and iPad, on your Linux desktop.**

Wireless screen mirroring, audio, touch control, keyboard input and mouse-wheel scrolling — without a USB cable during normal use or a companion iOS app.

![Platform](https://img.shields.io/badge/platform-Linux-1793D1?logo=linux&logoColor=white)
![Desktop](https://img.shields.io/badge/desktop-Hyprland-00A8B5)
![Python](https://img.shields.io/badge/Python-PyQt6-3776AB?logo=python&logoColor=white)
![Status](https://img.shields.io/badge/status-early%20release-orange)

</div>

> Independent, unofficial project. Not affiliated with Apple. This is AirPlay plus Bluetooth HID, not Apple's native macOS iPhone Mirroring protocol.

## Features

| Feature | Status |
| --- | --- |
| Wireless screen mirroring and audio | Working in maintainer's setup |
| Absolute touch control and swipes | Working |
| Physical keyboard and mouse-wheel scrolling | Working |
| iPhone / iPad support, one active AirPlay session | Working |
| Portrait / landscape window resizing | Working |
| Right-click overlay toolbar | Working |
| Disconnect AirPlay without stopping the service | Working |
| Automatic window opening / closing | Working |
| Reconnection and desktop startup | Working in maintainer's setup |
| Universal Clipboard | Not implemented |
| Control while iOS is locked / display off | Not implemented |

The maintainer has tested an iPhone 14 Pro Max and an iPad Pro M4 11-inch on CachyOS / Hyprland. The portable installer is new and has **not yet been validated on a clean physical machine**. Other iOS versions, adapters, Linux distributions and desktop environments are not guaranteed. The requested AirPlay frame rate is not a measured performance guarantee.

## Requirements

- Arch Linux or CachyOS (x86-64), systemd, a graphical session with XWayland.
- Bluetooth Classic-capable adapter and a trusted local Wi-Fi/Ethernet network shared with the Apple device.
- Working PipeWire-Pulse or PulseAudio sound server, internet access to install packages, sudo privileges.
- Keep a wired keyboard/mouse or built-in touchpad available during setup.

**Important:** full touch/keyboard support disables the BlueZ `input` plugin globally. This can affect ordinary Bluetooth keyboards/mice. The installer asks before changing it, will restart Bluetooth, and does not overwrite an existing mirroring installation. Read the script before running it.

## Quick start

```bash
git clone https://github.com/ysnztrk021/iphone-mirror.git
cd iphone-mirror
bash install.sh
```

If the repository is private, ask for access first. Keep the checkout in place after installation. The script installs required packages using Arch's full upgrade transaction (`pacman -Syu`), builds the pinned UxPlay revision with the project's audio patch, installs the HID service and adds a desktop launcher. It starts in **video-only mode** until you configure your own device identities.

### 1. Connect the screen

Open Control Center on your iPhone or iPad, tap **Screen Mirroring**, and select **iPhone Mirror**. If prompted for a PIN, obtain it locally:

```bash
journalctl --user -u iphone-mirroring.service -f | grep --line-buffered 'CLIENT MUST NOW ENTER PIN'
```

Press Ctrl+C to exit the log viewer. Do not share PINs or unredacted debug logs. If a firewall is enabled, allow only the necessary UxPlay/mDNS traffic from your trusted local network; the installer does not open firewall ports. Do not expose the receiver to the public internet.

### 2. Enable touch and keyboard (one-time setup)

Pair your Apple device with the Linux Bluetooth adapter. If already paired, skip this pairing procedure. If pairing fails, ensure the HID service is active before continuing. On a PC with a single adapter, the maintainer used the following adapter class setting (may vary by hardware):

```bash
sudo btmgmt --index 0 class 5 192
bluetoothctl
```

Inside `bluetoothctl`:

```text
power on
system-alias iPhone-Mirror-HID
agent KeyboardDisplay
default-agent
pairable on
discoverable on
```

On iOS, open Settings → Bluetooth, select the receiver, and confirm the pairing code on both devices. In `bluetoothctl`, list paired devices and trust **only your own** device with `trust YOUR_BLUETOOTH_MAC`, then run `discoverable off`, `pairable off` and `quit`.

Enable **Settings → Accessibility → Zoom** on the iPhone/iPad. The screen does not need to be magnified. AssistiveTouch is not required in the maintainer's working setup.

While mirroring each device once, the receiver logs its model and separate AirPlay device ID:

```bash
journalctl --user -u iphone-mirroring.service -b --no-pager | grep 'connection request from'
```

Then run:

```bash
python configure-devices.py
```

Follow the prompts for each device's Bluetooth address, AirPlay ID and model. These two addresses may differ. You can skip the iPad or iPhone if you own only one. Device mappings remain in local configuration files, not Git. The utility restarts the two application services once; no rebuild is required. Unknown device identities are routed to video-only mode. Only one active mirror session is supported.

### 3. Use the application

| Input | Action |
| --- | --- |
| Left click / drag | Touch / swipe |
| Mouse wheel | Vertical touch swipe |
| Physical keyboard | Bluetooth HID keyboard input |
| Right click | Show / hide the control overlay |
| Stop button | End the active AirPlay session, keep the receiver service running |
| Rotation button | Adjust landscape touch orientation |
| Expand button | Enlarge / restore window |
| Audio button | Toggle AirPlay audio |

Keyboard layout and landscape orientation may require device-specific adjustment. Open the desktop launcher if your compositor does not process XDG autostart entries. For Hyprland Lua configurations, the maintainer uses this optional startup hook (add once, not if an equivalent hook already exists):

```lua
hl.on("hyprland.start", function()
    hl.exec_cmd("systemctl --user start iphone-mirroring.service")
end)
```

For older Hyprland configurations using hyprlang, use `exec-once = systemctl --user start iphone-mirroring.service` instead. Do not overwrite your existing compositor configuration.

## Architecture

```mermaid
flowchart LR
    A[iPhone / iPad] -->|AirPlay video and audio| B[Patched UxPlay]
    B -->|Local H.264 RTP| C[PyQt6 + GStreamer]
    C -->|Local authenticated-by-UID socket| D[Root-owned HID service]
    D -->|Bluetooth Classic HID| A
    B -->|Session identity and events| E[Session manager]
    E --> C
```

The pinned UxPlay source revision and patch are stored in `deployment/patches`. The root HID service retains the combined touch and keyboard descriptor and routes reports to the configured Bluetooth peer. The graphical application runs as the normal user. Audio uses the maintainer's FDK-AAC / PulseAudio configuration. The service and desktop files are generated for the installing user's checkout path and UID.

## Troubleshooting

```bash
systemctl --user status iphone-mirroring.service --no-pager
systemctl status iphone-mirror-hid.service --no-pager
journalctl --user -u iphone-mirroring.service -n 50 --no-pager
sudo journalctl -u iphone-mirror-hid.service -n 50 --no-pager
```

| Symptom | Check |
| --- | --- |
| Receiver not visible | Same local network, firewall, avahi service |
| PIN requested | PIN journal command above |
| Video works but input does not | Bluetooth pairing, Zoom, exact device ID/model mapping and HID service |
| Wrong touch orientation | Rotation toolbar button |
| Keyboard layout mismatch | iOS physical keyboard settings if available; current mapping depends on device layout |
| Missing audio | PulseAudio compatibility server and GStreamer `pulsesink` / `fdkaacdec` |
| Bluetooth mouse stops working | BlueZ input plugin conflict; uninstall to restore normal configuration |

The installer checks required GStreamer elements before deploying services. It intentionally refuses to overwrite an existing installation. For failed or interrupted installs, inspect the errors rather than repeatedly running the installer. If the deployment marker was created, run the uninstall script below; the source checkout and dependencies are retained. The installer does not remove other Bluetooth devices or open firewall ports.

## Uninstall

```bash
bash uninstall.sh
```

This removes only the application services and launcher installed by this kit, removes its BlueZ override, and restarts Bluetooth. It keeps the source checkout, installed packages, and local user configuration. To remove the latter, delete `~/.config/iphone-mirror/devices.json` yourself. Existing Bluetooth pairings are not deleted.

## Roadmap

- [ ] Universal Clipboard
- [ ] Display-off mirroring, if a supported method is found
- [ ] Simplified device enrollment / graphical PIN dialog
- [ ] Clean-machine install tests and packaging for other distributions

## Credits and licensing

This project builds on [UxPlay](https://github.com/FDH2/UxPlay), [iconnect](https://github.com/sakethwithanh/iconnect), and the touchscreen research of [IceScreenTouch](https://github.com/shinplaster/IceScreenTouch). See their upstream license and copyright notices and the included `licenses/` directory. UxPlay is built from source, not shipped as a precompiled binary. Do not redistribute this repository publicly until all upstream license obligations and the license for the original application code have been reviewed. No license grant is implied by this README.

Apple, iPhone, iPad and AirPlay are trademarks of their respective owner. This is an independent interoperability project.
