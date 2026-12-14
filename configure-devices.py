#!/usr/bin/env python3
"""Generate local device routes; never upload the resulting JSON."""
import json, os, re, subprocess, sys
from pathlib import Path
if os.geteuid()==0: sys.exit('Run as your desktop user, not root.')
root=Path(__file__).resolve().parent
path=Path.home()/'.config/iphone-mirror/devices.json'
mac=re.compile(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}')
print('Paired Bluetooth devices:')
subprocess.run(['bluetoothctl','devices','Paired'],check=False)
print('\nAirPlay identity: connect each device and run in another terminal:\n  journalctl --user -u iphone-mirroring.service -b --no-pager | grep "connection request from"\n')
old=json.loads(path.read_text()) if path.exists() else {}
result={}
for role in ('iphone','ipad'):
    prev=old.get(role,{})
    print(f'\n{role}: press Enter to keep existing value; type - at Bluetooth prompt to disable.')
    bt=input(f'Bluetooth MAC [{prev.get("bluetooth", "skip")}]: ').strip().upper() or prev.get('bluetooth','')
    if bt in ('','-'): continue
    aid=input(f'AirPlay deviceID [{prev.get("airplay", "")}]: ').strip().upper() or prev.get('airplay','')
    model=input(f'AirPlay model [{prev.get("model", "")}]: ').strip() or prev.get('model','')
    if not mac.fullmatch(bt) or not mac.fullmatch(aid) or not re.fullmatch(r'i(?:Phone|Pad)\d+,\d+',model) or not model.startswith('iPhone' if role=='iphone' else 'iPad'):
        sys.exit('Invalid device details. No changes written.')
    result[role]={'bluetooth':bt,'airplay':aid,'model':model}
if len({v['bluetooth'] for v in result.values()})!=len(result) or len({v['airplay'] for v in result.values()})!=len(result): sys.exit('Duplicate device identity.')
path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
fd=os.open(path.with_suffix('.tmp'),os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
with os.fdopen(fd,'w') as f: json.dump(result,f,indent=2)
os.chmod(path.with_suffix('.tmp'),0o600); os.replace(path.with_suffix('.tmp'),path)
subprocess.run(['sudo','install','-o','root','-g','root','-m','600',str(path),'/opt/iphone-mirror/devices.json'],check=True)
subprocess.run(['systemctl','--user','stop','iphone-mirroring.service'],check=True)
subprocess.run(['sudo','systemctl','restart','iphone-mirror-hid.service'],check=True)
subprocess.run(['systemctl','--user','start','iphone-mirroring.service'],check=True)
print('Saved local device routes. Pair/trust the devices if necessary; enable Accessibility > Zoom.')
