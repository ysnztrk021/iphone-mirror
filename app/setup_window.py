import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (QApplication,QWidget,QVBoxLayout,QLabel,QPushButton,QComboBox,QMessageBox)
CONFIG=Path.home()/'.config/iphone-mirror/devices.json'
PATTERN=re.compile(r'connection request from (.*?) \((i(?:Phone|Pad)\d+,\d+)\) with deviceID = ((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})')
def run(*args):
    return subprocess.check_output(args,text=True,stderr=subprocess.STDOUT,timeout=10)
class Setup(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('iPhone Mirroring')
        self.resize(490,350)
        self.setStyleSheet('QWidget {background:#17191e;color:#eef2f6;font-size:15px;} QPushButton,QComboBox {background:#303641;padding:10px;border-radius:6px;}')
        layout=QVBoxLayout(self)
        self.status=QLabel('AirPlay and Bluetooth are ready.')
        layout.addWidget(self.status)
        label=QLabel('Pair your iPhone or iPad in Bluetooth settings, then connect it using Screen Mirroring. Enable Settings → Accessibility → Zoom on iOS.')
        label.setWordWrap(True);layout.addWidget(label)
        button=QPushButton('Open Bluetooth settings')
        button.clicked.connect(self.bluetooth);layout.addWidget(button)
        layout.addWidget(QLabel('Detected AirPlay device'))
        self.air=QComboBox();layout.addWidget(self.air)
        layout.addWidget(QLabel('Paired Bluetooth device'))
        self.bt=QComboBox();layout.addWidget(self.bt)
        button=QPushButton('Enable touch and keyboard for selected device')
        button.clicked.connect(self.save);layout.addWidget(button)
        self.timer=QTimer(self);self.timer.timeout.connect(self.refresh);self.timer.start(2500)
        self.refresh()
    def bluetooth(self):
        for command in (['kcmshell6','kcm_bluetooth'],['blueman-manager'],['gnome-control-center','bluetooth']):
            import shutil
            if shutil.which(command[0]):
                subprocess.Popen(command);return
        QMessageBox.information(self,'Bluetooth','Open your desktop Bluetooth settings and pair your Apple device.')
    def populate(self,box,entries):
        old=box.currentData()
        if [box.itemData(i) for i in range(box.count())]==[v for _,v in entries]: return
        box.clear()
        for label,value in entries:box.addItem(label,value)
        index=box.findData(old)
        if index>=0:box.setCurrentIndex(index)
    def refresh(self):
        try:
            logs=run('journalctl','--user','-u','iphone-mirroring.service','-b','--no-pager','-o','cat')
            found={}
            for name,model,mac in PATTERN.findall(logs):
                found[mac.upper()]=(name,model,mac.upper())
            self.populate(self.air,[(f'{n} ({m})',(m,a)) for n,m,a in reversed(list(found.values()))])
            paired=run('bluetoothctl','devices','Paired')
            entries=[]
            for line in paired.splitlines():
                match=re.match(r'Device ((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}) (.*)',line)
                if match:entries.append((match[2],match[1].upper()))
            self.populate(self.bt,entries)
        except (OSError,subprocess.SubprocessError) as e:
            self.status.setText('Device discovery unavailable; check Bluetooth.')
    def save(self):
        air=self.air.currentData();bt=self.bt.currentData()
        if not air or not bt:
            QMessageBox.warning(self,'Devices','Pair and mirror your device first.');return
        model,aid=air
        role='iphone' if model.startswith('iPhone') else 'ipad'
        if QMessageBox.question(self,'Confirm device','Do both selections refer to the same Apple device?')!=QMessageBox.StandardButton.Yes:return
        try:
            old=json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
            old[role]={'bluetooth':bt,'airplay':aid,'model':model}
            if len({v['bluetooth'] for v in old.values()})!=len(old) or len({v['airplay'] for v in old.values()})!=len(old):
                raise ValueError('Device already assigned to another role.')
            CONFIG.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            with tempfile.NamedTemporaryFile(mode='w',dir=CONFIG.parent,delete=False) as f:
                json.dump(old,f,indent=2);tmp=f.name
            try:
                # Use the system authentication agent; never grant passwordless sudo.
                subprocess.run(['pkexec','/usr/bin/install','-o','root','-g','root','-m','600',tmp,'/opt/iphone-mirror/devices.json'],check=True)
                os.replace(tmp,CONFIG)
            finally:
                if os.path.exists(tmp):os.unlink(tmp)
            subprocess.run(['systemctl','--user','stop','iphone-mirroring.service'],check=True)
            try:
                subprocess.run(['pkexec','/usr/bin/systemctl','restart','iphone-mirror-hid.service'],check=True)
            finally:
                subprocess.run(['systemctl','--user','start','iphone-mirroring.service'],check=True)
            self.status.setText('Device configured. Reconnect Screen Mirroring.')
        except (OSError,ValueError,subprocess.SubprocessError) as e:
            QMessageBox.warning(self,'Setup error',str(e))
if __name__=='__main__':
    app=QApplication(sys.argv)
    w=Setup();w.show()
    sys.exit(app.exec())
