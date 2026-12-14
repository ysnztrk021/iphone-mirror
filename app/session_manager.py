import subprocess
import signal
import sys
import os
import queue
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
client = None
import json
_config = Path.home() / '.config/iphone-mirror/devices.json'
_records = json.loads(_config.read_text()) if _config.exists() else {}
DEVICE_ROUTES = {(v['airplay'], v['model']): k for k, v in _records.items() if k in ('iphone', 'ipad')}
DEVICE_LINE = re.compile(r"^connection request from .* \(([^()]*)\) with deviceID = ([0-9A-Fa-f:]{17})\s*$")

# Run the PIN window separately from the receiver manager.
pin_dialog = None
current_pin = None

def hide_pin():
    global pin_dialog, current_pin
    if pin_dialog is not None:
        if pin_dialog.poll() is None:
            pin_dialog.terminate()
            try:
                pin_dialog.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pin_dialog.kill()
                pin_dialog.wait()
        pin_dialog = None
    current_pin = None

def show_pin(code):
    global pin_dialog, current_pin
    if current_pin == code and pin_dialog is not None and pin_dialog.poll() is None:
        return
    hide_pin()
    try:
        pin_dialog = subprocess.Popen(
            ["/usr/bin/python", str(ROOT / "app/airplay_pin.py")],
            stdin=subprocess.PIPE, text=True, cwd=ROOT
        )
        pin_dialog.stdin.write(code + "\n")
        pin_dialog.stdin.close()
        current_pin = code
    except (OSError, ValueError):
        print("[APP] Unable to open PIN window; see receiver log.", flush=True)

def stop_client():
    global client
    if client is not None:
        if client.poll() is None:
            client.terminate()
            try:
                client.wait(timeout=2)
            except subprocess.TimeoutExpired:
                client.kill()
                client.wait()
        client = None
        print("[APP] Fenetre fermee", flush=True)

def start_client(target):
    global client
    if client is None or client.poll() is not None:
        client = subprocess.Popen(
            ["/usr/bin/python", "-u",
             str(ROOT / "control/mirror_touch.py"), "client"],
            cwd=ROOT,
            env=dict(os.environ, IPHONE_MIRROR_UXPLAY_PID=str(uxplay.pid),
                      IPHONE_MIRROR_HID_TARGET=target)
        )
        print(f"[APP] AirPlay HID route: {target}", flush=True)


shutdown_requested = False

def shutdown(*args):
    global shutdown_requested
    shutdown_requested = True

signal.signal(signal.SIGTERM, shutdown)
signal.signal(signal.SIGINT, shutdown)

def read_events(proc, events):
    try:
        for line in proc.stdout:
            pin = re.search(r"CLIENT MUST NOW ENTER PIN[^0-9]*(\d{4})(?!\d)", line, re.I)
            if pin:
                print(line.rstrip(), flush=True)
                events.put(("pin", pin.group(1)))
            elif line.strip().startswith("connection request from"):
                match = DEVICE_LINE.match(line.strip())
                route = DEVICE_ROUTES.get((match[2].upper(), match[1]), "disabled") if match else "disabled"
                # Preserve the log for diagnosis and queue the device before video-start events.
                print(line.rstrip(), flush=True)
                events.put(("device", route))
            elif "RTP_Shutdown" in line or "Open connections: 0" in line:
                events.put("stop")
            elif ("starting mirroring" in line or
                  "Begin streaming to GStreamer video pipeline" in line):
                events.put("start")
            elif not line.startswith(("raop_rtp video:", "raop_rtp audio:",
                                      "Looking for X11", "raop_ntp", "GStreamer unhandled")):
                print(line.rstrip(), flush=True)
    finally:
        events.put("eof")

def stop_receiver(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

while not shutdown_requested:
    events = queue.Queue()
    requested = False
    candidate = None
    active_target = None
    ambiguous = False
    uxplay = subprocess.Popen(
        [
        "/usr/bin/stdbuf", "-oL", "-eL",
        str(ROOT / "references/uxplay-clean/build/uxplay"),
        "-d", "-rc", "/dev/null",
        "-n", "iPhone Mirror",
        "-p", "35000", "-pin", "-fps", "120", "-s", "1920x1080@60", "-s", "1920x1080@120", "-vsync", "-as", "pulsesink buffer-time=1 latency-time=1",
        "-vrtp",
        "config-interval=1 ! udpsink host=127.0.0.1 port=35010 sync=false"
    ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        errors="replace"
    )
    reader = threading.Thread(target=read_events, args=(uxplay, events), daemon=True)
    try:
        reader.start()
        print("[APP] En attente de connexion AirPlay", flush=True)
        while not shutdown_requested:
            if client is not None and client.poll() == 42:
                requested = True
                print("[APP] Deconnexion demandee depuis la fenetre", flush=True)
                break
            try:
                event = events.get(timeout=0.1)
            except queue.Empty:
                continue
            if client is not None and client.poll() == 42:
                requested = True
                break
            if shutdown_requested:
                break
            if isinstance(event, tuple) and event[0] == "pin":
                show_pin(event[1])
            elif isinstance(event, tuple) and event[0] == "device":
                route = event[1]
                if active_target is not None and route != active_target:
                    # No attempt to change the destination of a live window.
                    # End this receiver session and let the next one select afresh.
                    stop_client()
                    requested = True
                    print("[APP] Conflicting AirPlay identity; receiver reset for safety", flush=True)
                    break
                if candidate is not None and candidate != route:
                    ambiguous = True
                candidate = route
            elif event == "start":
                hide_pin()
                if active_target is None:
                    active_target = candidate if candidate is not None and not ambiguous else "disabled"
                    if active_target == "disabled":
                        print("[APP] Unknown or ambiguous AirPlay device: video only", flush=True)
                start_client(active_target)
            elif event == "stop":
                hide_pin()
                stop_client()
                candidate = None
                active_target = None
                ambiguous = False
            elif event == "eof":
                break
    finally:
        hide_pin()
        stop_client()
        stop_receiver(uxplay)
        reader.join(timeout=2)
        uxplay.stdout.close()
    if shutdown_requested:
        break
    if not requested:
        # Keep the existing systemd recovery behaviour for unexpected failures.
        sys.exit(1)
