#!/usr/bin/env python3
import os, sys, socket, struct, threading, signal, select, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'references/iconnect/input'))

def address(uid, target=None):
    # The original socket remains the iPhone route (also used by launch-app's readiness probe).
    if target is None:
        target = os.environ.get("IPHONE_MIRROR_HID_TARGET", "disabled")
    suffix = {"iphone": "", "ipad": "-ipad", "disabled": "-disabled"}[target]
    return '\0iphone-mirror-absolute-' + str(uid) + suffix

def mouse(buttons=0, x=16384, y=16384, wheel=0):
    return b'\x02' + struct.pack('<BHHb', buttons & 7, max(0,min(32767,x)), max(0,min(32767,y)), max(-127,min(127,wheel)))

def keyboard(mods=0, keys=()):
    keys = list(keys)
    keys = [1]*6 if len(keys)>6 else keys+[0]*(6-len(keys))
    return bytes([1, mods, 0, *keys])

def server():
    if os.geteuid()!=0 or 'SUDO_UID' not in os.environ:
        sys.exit('Lancer le serveur avec sudo.')
    uid=int(os.environ['SUDO_UID'])
    import dbus, dbus.mainloop.glib
    from gi.repository import GLib
    import hid_descriptor as hid
    hid.REPORT_DESCRIPTOR = (Path(__file__).parent / "touch_descriptor.bin").read_bytes()
    hid.REPORT_DESCRIPTOR_HEX = hid.REPORT_DESCRIPTOR.hex()
    from btkbd_server import HIDProfile,HID_UUID,build_sdp_xml,L2CAPListener,handle_ctrl_message,reconnect_loop
    xml = build_sdp_xml()
    assert hid.REPORT_DESCRIPTOR_HEX in xml.lower(), 'Descripteur SDP incorrect' 
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus=dbus.SystemBus(); path='/com/iphonemirror/hid'
    profile=HIDProfile(bus,path)
    manager=dbus.Interface(bus.get_object('org.bluez','/org/bluez'),'org.bluez.ProfileManager1')
    manager.RegisterProfile(path,HID_UUID,dbus.Dictionary({'ServiceRecord':dbus.String(xml),'Role':dbus.String('server'),'RequireAuthentication':dbus.Boolean(True),'RequireAuthorization':dbus.Boolean(True)},signature='sv'))
    # Each allowed device owns its own pair of L2CAP channels.
    import json
    config = Path('/opt/iphone-mirror/devices.json')
    records = json.loads(config.read_text()) if config.exists() else {}
    devices = {k: v['bluetooth'] for k, v in records.items() if k in ('iphone', 'ipad')}
    stop = threading.Event()
    local_listeners = []
    active_local = set()
    local_lock = threading.Lock()
    peers = {}
    transports = []

    def close_socket(sock):
        try: sock.shutdown(socket.SHUT_RDWR)
        except OSError: pass
        try: sock.close()
        except OSError: pass

    class BoundControl:
        # Reply only to the exact control socket that supplied the request.
        def __init__(self, sock): self.sock = sock
        def send(self, data):
            try:
                return self.sock.send(data, socket.MSG_DONTWAIT) == len(data)
            except OSError:
                return False

    class PeerChannel:
        def __init__(self, mac, psm):
            self.mac, self.psm = mac, psm
            self.lock = threading.Lock()
            self.sock = None
        def get(self):
            with self.lock: return self.sock
        def drop(self, sock):
            with self.lock:
                if self.sock is sock:
                    self.sock = None
            close_socket(sock)
        def attach(self, sock, replace=False):
            try:
                if sock.getpeername()[0].upper() != self.mac:
                    close_socket(sock)
                    return False
            except OSError:
                close_socket(sock)
                return False
            with self.lock:
                old = self.sock
                if stop.is_set() or (old is not None and not replace):
                    close_socket(sock)
                    return False
                self.sock = sock
            if old is not None:
                close_socket(old)
            print(f"[HID] {self.mac} PSM {self.psm} connected", flush=True)
            threading.Thread(target=self.read, args=(sock,), daemon=True).start()
            return True
        def read(self, sock):
            try:
                while not stop.is_set():
                    data = sock.recv(4096)
                    if not data: break
                    if self.psm == 17:
                        handle_ctrl_message(BoundControl(sock), data)
            except OSError:
                pass
            finally:
                self.drop(sock)
        def close(self):
            sock = self.get()
            if sock is not None: self.drop(sock)

    def accept_loop(transport, psm):
        while not stop.is_set():
            try: sock, addr = transport._srv.accept()
            except OSError: return
            pair = peers.get(addr[0].upper())
            if pair is None:
                close_socket(sock)
                continue
            pair[psm].attach(sock, replace=True)

    def reconnect(mac):
        pair = peers[mac]
        while not stop.wait(3.0):
            for psm in (17, 19):
                slot = pair[psm]
                if slot.get() is not None: continue
                sock = None
                try:
                    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
                    sock.settimeout(4.0)
                    sock.connect((mac, psm))
                    sock.settimeout(None)
                    slot.attach(sock)
                except OSError:
                    if sock is not None: close_socket(sock)
                    break

    def encode(body):
        # The existing keyboard and 2-finger digitizer reports are unchanged.
        if body[0] == 1 and len(body) == len(keyboard()):
            return bytes([0xA1]) + body
        if body[0] == 2 and len(body) == len(mouse()):
            buttons, x, y, wheel = struct.unpack("<BHHb", body[1:])
            if x > 32767 or y > 32767: return None
            x = round(x * 10000 / 32767)
            y = round(y * 10000 / 32767)
            tip = 1 if buttons & 1 else 0
            touch = struct.pack("<BBHH", tip, 0, x, y) + bytes(6) + bytes([1])
            return bytes([0xA1, 2]) + touch
        return None

    def send(target, body):
        if target not in devices or not body: return False
        payload = encode(body)
        if payload is None: return False
        mac = devices[target]
        pair = peers[mac]
        c, i = pair[17].get(), pair[19].get()
        if c is None or i is None: return False
        try:
            if any(s.getpeername()[0].upper() != mac for s in (c, i)): return False
            deadline = time.monotonic() + 0.1
            while True:
                try:
                    return i.send(payload, socket.MSG_DONTWAIT) == len(payload)
                except BlockingIOError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not select.select([], [i], [], remaining)[1]:
                        return None
        except (OSError, ValueError):
            pair[19].drop(i)
            return False

    def relay(listener, target):
        while not stop.is_set():
            try: conn, _ = listener.accept()
            except OSError: return
            with conn:
                try:
                    _, peer, _ = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    if peer != uid: continue
                except OSError:
                    continue
                with local_lock: active_local.add(conn)
                last_position = None
                used = False
                warned = False
                try:
                    while not stop.is_set():
                        data = conn.recv(64)
                        if not data: break
                        if target not in devices: continue
                        if encode(data) is None: continue
                        if not used:
                            print(f"[HID] Input route: {target} / {devices[target]}", flush=True)
                            used = True
                        result = send(target, data)
                        if result is True and data[0] == 2:
                            _, x, y, _ = struct.unpack('<BHHb', data[1:])
                            last_position = (x, y)
                        if result is True and warned:
                            print(f"[HID] {target}: input restored", flush=True)
                            warned = False
                        elif result is False and not warned:
                            print(f"[HID] {target}: waiting for Bluetooth HID", flush=True)
                            warned = True
                except OSError:
                    pass
                finally:
                    if used:
                        send(target, keyboard())
                        if last_position is not None: send(target, mouse(0, *last_position))
                    with local_lock: active_local.discard(conn)

    try:
        for mac in devices.values():
            peers[mac] = {psm: PeerChannel(mac, psm) for psm in (17, 19)}
        # Reuse the original listener's Bluetooth bind configuration.
        for psm, label in ((17, 'CONTROL'), (19, 'INTERRUPT')):
            transport = L2CAPListener(psm, label)
            transports.append(transport)
        for target in ("iphone", "ipad", "disabled"):
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            local_listeners.append(listener)
            listener.bind(address(uid, target)); listener.listen(2)
            threading.Thread(target=relay, args=(listener, target), daemon=True).start()
        for psm, transport in zip((17, 19), transports):
            threading.Thread(target=accept_loop, args=(transport, psm), daemon=True).start()
        for mac in devices.values():
            threading.Thread(target=reconnect, args=(mac,), daemon=True).start()
        loop = GLib.MainLoop()
        signal.signal(signal.SIGTERM, lambda *_: loop.quit())
        signal.signal(signal.SIGINT, lambda *_: loop.quit())
        print("[OK] Multi-device HID ready: iPhone + iPad", flush=True)
        loop.run()
    finally:
        stop.set()
        with local_lock:
            for conn in list(active_local): close_socket(conn)
        for listener in local_listeners: close_socket(listener)
        for transport in transports: close_socket(transport._srv)
        for pair in peers.values():
            for slot in pair.values(): slot.close()
        try: manager.UnregisterProfile(path)
        except dbus.DBusException: pass


def client():
    if os.geteuid()==0: sys.exit('Lancer la fenêtre sans sudo.')
    os.environ['QT_QPA_PLATFORM']='xcb'
    from PyQt6.QtCore import Qt,QEvent,QTimer
    from PyQt6.QtGui import QImage,QPixmap,QIcon
    import gi
    gi.require_version("Gst", "1.0")
    gi.require_version("GstVideo", "1.0")
    from gi.repository import Gst,GstVideo
    Gst.init(None)
    pipeline=Gst.parse_launch('udpsrc address=127.0.0.1 port=35010 buffer-size=2097152 caps="application/x-rtp,media=video,clock-rate=90000,encoding-name=H264,payload=96" ! rtph264depay ! h264parse ! avdec_h264 ! queue max-size-buffers=1 max-size-bytes=0 max-size-time=0 leaky=downstream ! videoconvert ! video/x-raw,format=RGB ! appsink name=frames sync=false max-buffers=1 drop=true')
    sink=pipeline.get_by_name("frames")
    from PyQt6.QtWidgets import QApplication,QWidget,QLabel,QVBoxLayout,QSizePolicy,QHBoxLayout,QToolButton,QStyle
    from evdev import ecodes as e
    # Physical evdev key positions to USB HID usages; iOS applies its own layout.
    mapping={getattr(e,'KEY_'+c):4+i for i,c in enumerate('ABCDEFGHIJKLMNOPQRSTUVWXYZ')}
    mapping.update({getattr(e,'KEY_'+c):30+i for i,c in enumerate('1234567890')})
    for name,val in {'ENTER':40,'ESC':41,'BACKSPACE':42,'TAB':43,'SPACE':44,'MINUS':45,'EQUAL':46,'LEFTBRACE':47,'RIGHTBRACE':48,'BACKSLASH':49,'SEMICOLON':51,'APOSTROPHE':52,'GRAVE':53,'COMMA':54,'DOT':55,'SLASH':56,'CAPSLOCK':57,'INSERT':73,'HOME':74,'PAGEUP':75,'DELETE':76,'END':77,'PAGEDOWN':78,'RIGHT':79,'LEFT':80,'DOWN':81,'UP':82,'102ND':100}.items(): mapping[getattr(e,'KEY_'+name)]=val
    mapping.update({getattr(e,'KEY_F'+str(n)):57+n for n in range(1,13)})
    # USB HID positions, independent of the active XKB layout. iOS applies its own layout.
    # XWayland native scan codes are XKB keycodes (evdev + 8).
    import subprocess
    try:
        xkb = subprocess.check_output(["setxkbmap", "-query"], text=True, timeout=2,
                                      stderr=subprocess.DEVNULL)
        print("[KEYBOARD] XWayland configuration:\n" + xkb.strip(), flush=True)
    except (OSError, subprocess.SubprocessError):
        print("[KEYBOARD] XKB query unavailable; using physical key positions.", flush=True)
    for name,val in {
        'NUMLOCK':83,'KPSLASH':84,'KPASTERISK':85,'KPMINUS':86,
        'KPPLUS':87,'KPENTER':88,'KP1':89,'KP2':90,'KP3':91,
        'KP4':92,'KP5':93,'KP6':94,'KP7':95,'KP8':96,'KP9':97,
        'KP0':98,'KPDOT':99,'KPEQUAL':103,'KPCOMMA':133,
        'SYSRQ':70,'SCROLLLOCK':71,'PAUSE':72,'COMPOSE':101,
    }.items():
        code=getattr(e,'KEY_'+name,None)
        if code is not None: mapping[code]=val
    mapping.update({getattr(e,'KEY_F'+str(n)):104+n-13 for n in range(13,25)
                    if hasattr(e,'KEY_F'+str(n))})
    mods={getattr(e,'KEY_'+name):1<<i for i,name in enumerate(('LEFTCTRL','LEFTSHIFT','LEFTALT','LEFTMETA','RIGHTCTRL','RIGHTSHIFT','RIGHTALT','RIGHTMETA'))}
    s=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    try: s.connect(address(os.getuid()))
    except OSError as ex: sys.exit(f'Serveur inaccessible : {ex}')
    s.settimeout(.1)
    class Pad(QWidget):
        def __init__(self):
            super().__init__(); self.setWindowTitle('iPhone Mirroring'); self.resize(390,760)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus); self.setMouseTracking(True)
            self.last=None; self.buttons=0; self.keys=set(); self.mod=0; self.wheel=0; self.failed=False
            self.setStyleSheet('background:#161b22;color:#eef2f6;font-size:16px;')
            layout=QVBoxLayout(self); label=QLabel('iPhone Mirror\n\nZone de contrôle souris et clavier\nF12 : fermer'); label.setAlignment(Qt.AlignmentFlag.AlignCenter); label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents); layout.addWidget(label); self.label=label
            layout.setContentsMargins(0,0,0,0)
            layout.setSpacing(0)
            self.toolbar=QWidget(self)
            self.toolbar.setObjectName("mirrorToolbar")
            self.toolbar.setFixedHeight(64)
            self.toolbar.setStyleSheet("""
                QWidget#mirrorToolbar { background:#20232b; }
                QToolButton { background:#343842; color:#f2f3f5; border:none;
                    border-radius:10px; padding:8px; font-size:17px; min-width:32px; min-height:28px; }
                QToolButton:hover { background:#454b59; }
                QToolButton#disconnect { background:#8d303b; }
                QToolButton#disconnect:hover { background:#b13c49; }
            """)
            tools=QHBoxLayout(self.toolbar)
            tools.setContentsMargins(10,8,10,8)
            tools.setSpacing(8)
            def tool(text, tip, callback, standard=None):
                b=QToolButton(self.toolbar)
                b.setText(text)
                b.setToolTip(tip)
                b.setAccessibleName(tip)
                b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                if standard is not None:
                    b.setIcon(self.style().standardIcon(standard))
                else:
                    b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
                b.clicked.connect(callback)
                tools.addWidget(b)
                return b
            disconnect=tool("Stop", "Déconnecter AirPlay", self.disconnect_airplay)
            disconnect.setObjectName("disconnect")
            self.rotate_button=tool("↻", "Rotation du tactile (Ctrl+R)", self.rotate_touch)
            self.expand_button=tool("⛶", "Agrandir / restaurer", self.toggle_expanded)
            self.audio_button=tool("Son", "Couper / rétablir le son AirPlay", self.toggle_audio)
            tools.addStretch(1)
            layout.setStretch(0,1)
            self.toolbar.hide()
            self.toolbar.installEventFilter(self)
            for b in self.toolbar.findChildren(QToolButton):
                b.installEventFilter(self)
            self.expanded_geometry=None
            self.audio_muted=False
            label.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Ignored)
            label.setText('En attente de la recopie AirPlay…\nF12 : fermer')
            self.frame=None
            self.last_frame_at=0.0
            self.stream_active=False
            self.orientation=None
            self.portrait_geometry=None
            self.pending=None; self.position=None
            self.input_timer=QTimer(self); self.input_timer.setTimerType(Qt.TimerType.PreciseTimer)
            self.input_timer.timeout.connect(self.flush_motion); self.input_timer.start(33)
            self.timer=QTimer(self); self.timer.timeout.connect(self.video); self.timer.start(8)
        def video(self):
            msg=pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR)
            if msg:
                err,debug=msg.parse_error(); print('[VIDEO]',err,debug,flush=True); self.timer.stop(); self.label.setText(str(err)); return
            sample=sink.emit('try-pull-sample',0)
            if sample is None: return
            self.last_frame_at=time.monotonic()
            if not self.stream_active:
                self.stream_active=True
                self.show()
                self.raise_()
                self.activateWindow()
                self.setFocus()
            info=GstVideo.VideoInfo.new_from_caps(sample.get_caps())
            buf=sample.get_buffer()
            ok,mapped=buf.map(Gst.MapFlags.READ)
            if not ok: return
            try:
                self.frame=QImage(bytes(mapped.data),info.width,info.height,info.stride[0],QImage.Format.Format_RGB888).copy()
            finally: buf.unmap(mapped)
            self.update_orientation()
            self.render_frame()
        def render_frame(self):
            if self.frame is not None:
                self.label.setPixmap(QPixmap.fromImage(self.frame).scaled(self.label.contentsRect().size(),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.FastTransformation))
        def update_orientation(self):
            if self.frame is None or self.frame.isNull():
                return

            orientation = "landscape" if self.frame.width() > self.frame.height() else "portrait"

            if orientation == self.orientation:
                return

            previous = self.orientation
            self.orientation = orientation
            self.release()
            if self.expanded_geometry is not None:
                old_geometry=self.expanded_geometry
                self.expanded_geometry=None
                self.setGeometry(old_geometry)

            if orientation == "landscape":
                self.portrait_geometry = self.geometry()
                self.fit_landscape()
            elif previous == "landscape":
                if self.portrait_geometry is not None:
                    self.setGeometry(self.portrait_geometry)
                self.enforce_ratio()
            else:
                self.enforce_ratio()

        def fit_landscape(self):
            area = self.screen().availableGeometry()
            ratio = self.frame.width() / self.frame.height()

            extra_w = max(0, self.frameGeometry().width() - self.width())
            extra_h = max(0, self.frameGeometry().height() - self.height())

            max_w = max(1, area.width() - extra_w)
            max_h = max(1, area.height() - extra_h)

            width = min(max_w, round(max_h * ratio))
            height = round(width / ratio)

            self.resize(width, height)
            self.move(
                area.x() + (area.width() - width - extra_w) // 2,
                area.y() + (area.height() - height - extra_h) // 2
            )

        def resizeEvent(self,ev):
            super().resizeEvent(ev)
            if hasattr(self, "toolbar"):
                self.place_toolbar()
            if getattr(self, "frame", None) is not None:
                self.render_frame()

                if self.orientation == "portrait" and self.expanded_geometry is None:
                    if not hasattr(self, "ratio_timer"):
                        self.ratio_timer = QTimer(self)
                        self.ratio_timer.setSingleShot(True)
                        self.ratio_timer.timeout.connect(self.enforce_ratio)
                    self.ratio_timer.start(60)

        def enforce_ratio(self):
            if self.frame is None or self.orientation != "portrait" or self.expanded_geometry is not None:
                return

            area = self.screen().availableGeometry()
            ratio = self.frame.width() / self.frame.height()

            bar = 0
            extra_w = max(0, self.frameGeometry().width() - self.width())
            extra_h = max(0, self.frameGeometry().height() - self.height())
            height = max(1, min(self.height()-bar, area.height()-extra_h-bar))
            width = max(1, min(area.width()-extra_w, round(height * ratio)))
            height = round(width / ratio) + bar

            if abs(self.width() - width) > 1 or abs(self.height() - height) > 1:
                self.resize(width, height)

        def send(self,data):
            if self.failed: return
            try: s.sendall(data)
            except OSError:
                self.failed=True; self.label.setText('Serveur déconnecté. Fermer puis relancer.')
        def release(self):
            self.buttons=0; self.keys.clear(); self.mod=0; self.last=None; self.wheel=0
            self.pending=None
            self.send(keyboard())
            if self.position is not None: self.send(mouse(0,*self.position))
        def event(self,ev):
            if ev.type()==QEvent.Type.ShortcutOverride and self.hasFocus(): ev.accept(); return True
            if ev.type() in (QEvent.Type.KeyPress,QEvent.Type.KeyRelease) and self.hasFocus():
                press=ev.type()==QEvent.Type.KeyPress
                if not ev.isAutoRepeat():
                    if ev.key() == Qt.Key.Key_R and press and ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
                        self.rotate_touch()
                        return True
                    if ev.key()==Qt.Key.Key_F12 and press: self.close(); return True
                    code=int(ev.nativeScanCode())-8
                    if code in mods:
                        if press: self.mod|=mods[code]
                        else: self.mod&=~mods[code]
                    elif code in mapping:
                        if press: self.keys.add(mapping[code])
                        else: self.keys.discard(mapping[code])
                    self.send(keyboard(self.mod,sorted(self.keys)))
                ev.accept(); return True
            return super().event(ev)
        def focusOutEvent(self,ev): self.release(); super().focusOutEvent(ev)
        def coords(self, pos, clamp=False):
            if self.frame is None or self.frame.isNull():
                return None

            area = self.label.contentsRect()
            origin = self.label.mapTo(self, area.topLeft())

            fw = self.frame.width()
            fh = self.frame.height()

            scale = min(area.width() / fw, area.height() / fh)
            w = fw * scale
            h = fh * scale

            if w <= 1 or h <= 1:
                return None

            left = origin.x() + (area.width() - w) / 2
            top = origin.y() + (area.height() - h) / 2

            x = pos.x() - left
            y = pos.y() - top

            if not clamp and not (0 <= x < w and 0 <= y < h):
                return None

            u = max(0.0, min(1.0, x / w))
            v = max(0.0, min(1.0, y / h))

            if fw > fh:
                rotation = getattr(self, "touch_rotation", 90)

                if rotation == 90:
                    u, v = 1 - v, u
                elif rotation == 270:
                    u, v = v, 1 - u
                elif rotation == 180:
                    u, v = 1 - u, 1 - v

            return round(u * 32767), round(v * 32767)

        def leaveEvent(self,ev):
            self.pending=None
            if self.buttons and self.position is not None:
                self.buttons=0; self.send(mouse(0,*self.position))
            super().leaveEvent(ev)
        def mouseMoveEvent(self,ev):
            if not self.hasFocus(): return
            self.pending=self.coords(ev.position(),bool(self.buttons))
        def flush_motion(self):
            if getattr(self, "scroll_active", False):
                self.pending = None
                return
            p=self.pending; self.pending=None
            if self.hasFocus() and p is not None:
                self.position=p; self.send(mouse(self.buttons,*p))
        def button(self,ev,pressed):
            if getattr(self, "scroll_active", False):
                return
            p=self.coords(ev.position(),bool(self.buttons))
            self.pending=None
            bit={Qt.MouseButton.LeftButton:1,Qt.MouseButton.RightButton:2,Qt.MouseButton.MiddleButton:4}.get(ev.button(),0)
            if not bit: return
            if pressed and p is None: return
            if p is not None: self.position=p
            if self.position is None: return
            if pressed: self.buttons|=bit
            else: self.buttons&=~bit
            self.send(mouse(self.buttons,*self.position))
        def place_toolbar(self):
            self.toolbar.setGeometry(0, 0, self.width(), 64)
            self.toolbar.raise_()

        def toggle_toolbar(self):
            self.release()
            if self.toolbar.isVisible():
                self.toolbar.hide()
            else:
                self.place_toolbar()
                self.toolbar.show()
                self.toolbar.raise_()
            self.setFocus()

        def eventFilter(self, obj, ev):
            if ev.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick):
                if ev.button() == Qt.MouseButton.RightButton:
                    if ev.type() == QEvent.Type.MouseButtonPress:
                        self.toggle_toolbar()
                    return True
            return super().eventFilter(obj, ev)

        def mousePressEvent(self,ev):
            if ev.button() == Qt.MouseButton.RightButton:
                self.toggle_toolbar()
                ev.accept()
                return
            if self.toolbar.isVisible() and self.toolbar.geometry().contains(ev.position().toPoint()):
                self.release()
                ev.accept()
                return
            self.setFocus()
            self.button(ev,True)
        def mouseDoubleClickEvent(self,ev):
            if ev.button() == Qt.MouseButton.RightButton:
                ev.accept()
                return
            self.mousePressEvent(ev)
        def mouseReleaseEvent(self,ev):
            if ev.button() == Qt.MouseButton.RightButton:
                ev.accept()
                return
            self.button(ev,False)
        def wheelEvent(self, ev):
            if self.buttons or getattr(self, "scroll_active", False):
                ev.accept()
                return

            delta = ev.angleDelta().y()
            if not delta:
                ev.ignore()
                return

            p = self.coords(ev.position())
            if p is None:
                return

            self.setFocus()
            self.pending = None
            self.scroll_active = True

            area = self.label.contentsRect()
            origin = self.label.mapTo(self, area.topLeft())

            from PyQt6.QtCore import QPointF

            h = area.height()
            distance = min(h * 0.30, h * 0.12 * max(1, abs(delta) / 120))
            direction = 1 if delta > 0 else -1

            x = ev.position().x()
            y = max(origin.y() + h * 0.32,
                    min(origin.y() + h * 0.68, ev.position().y()))

            points = [
                self.coords(QPointF(x, y + direction * distance * i / 10), True)
                for i in range(11)
            ]

            if any(point is None for point in points):
                self.scroll_active = False
                return

            self.send(mouse(1, *points[0]))

            def step(i=1):
                if not getattr(self, "scroll_active", False):
                    return
                if i < len(points):
                    self.send(mouse(1, *points[i]))
                    QTimer.singleShot(8, lambda: step(i + 1))
                else:
                    self.send(mouse(0, *points[-1]))
                    self.position = points[-1]
                    self.scroll_active = False

            QTimer.singleShot(8, step)
            ev.accept()

        def rotate_touch(self):
            self.release()
            rotations = [90,270,0,180]
            current = getattr(self,"touch_rotation",90)
            self.touch_rotation = rotations[(rotations.index(current)+1)%4]
            self.rotate_button.setToolTip(f"Rotation tactile : {self.touch_rotation}° (Ctrl+R)")
            self.setFocus()

        def toggle_expanded(self):
            if self.frame is None:
                return
            self.release()
            if self.expanded_geometry is None:
                self.expanded_geometry=self.geometry()
                if hasattr(self,"ratio_timer"):
                    self.ratio_timer.stop()
                self.fit_landscape()
            else:
                geometry=self.expanded_geometry
                self.expanded_geometry=None
                self.setGeometry(geometry)
            self.setFocus()

        def toggle_audio(self):
            import json, subprocess
            pid=os.environ.get("IPHONE_MIRROR_UXPLAY_PID")
            if not pid:
                self.audio_button.setToolTip("Processus audio non identifié")
                return
            try:
                raw=subprocess.check_output(["pactl","-f","json","list","sink-inputs"],
                                            text=True, timeout=1)
                streams=[str(item["index"]) for item in json.loads(raw)
                         if str(item.get("properties",{}).get("application.process.id"))==pid]
                if not streams:
                    self.audio_button.setToolTip("Aucun flux AirPlay actif")
                    return
                target=not self.audio_muted
                for index in streams:
                    subprocess.run(["pactl","set-sink-input-mute",index,"1" if target else "0"],
                                   check=True, timeout=1)
                self.audio_muted=target
                self.audio_button.setText("Muet" if target else "Son")
                self.audio_button.setToolTip("Rétablir le son" if target else "Couper le son AirPlay")
            except (OSError,ValueError,KeyError,subprocess.SubprocessError) as ex:
                self.audio_button.setToolTip(f"Commande audio indisponible : {ex}")
            self.setFocus()

        def disconnect_airplay(self):
            self.release()
            self.timer.stop()
            self.input_timer.stop()
            self.hide()
            QApplication.exit(42)

        def closeEvent(self,ev):
            ev.ignore()
            self.disconnect_airplay()
    app=QApplication(sys.argv[:1])
    app.setApplicationName("iPhone Mirroring")
    app.setDesktopFileName("iphone-mirroring")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parents[1] / "app/assets/iphone-mirroring.svg")))
    pad=Pad()
    try:
        if pipeline.set_state(Gst.State.PLAYING)==Gst.StateChangeReturn.FAILURE: raise RuntimeError("Pipeline vidéo indisponible")
        exit_code=app.exec()
    finally:
        pipeline.set_state(Gst.State.NULL)
        s.close()
    sys.exit(exit_code)

if __name__=='__main__':
    if len(sys.argv)!=2 or sys.argv[1] not in ('server','client'): sys.exit('Usage: mirror_absolute.py server|client')
    (server if sys.argv[1]=='server' else client)()
