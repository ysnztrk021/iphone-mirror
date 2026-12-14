#!/usr/bin/env python3
"""Maintainer only: sanitize a COPY of the stable source tree, never live /opt files."""
import argparse, ast, re, sys
from pathlib import Path
ap=argparse.ArgumentParser(description=__doc__); ap.add_argument('checkout',type=Path); ap.add_argument('--apply',action='store_true'); a=ap.parse_args()
root=a.checkout.resolve()
paths=[root/'control/mirror_touch.py',root/'deployment/hid/control/mirror_touch.py',root/'app/session_manager.py']
changes={}
for p in paths:
    s=p.read_text(); original=s
    if p.name=='mirror_touch.py':
        pattern=r'(?m)^    devices\s*=\s*\{[^\n]+\}\s*$'
        replacement='''    import json
    config = Path('/opt/iphone-mirror/devices.json')
    records = json.loads(config.read_text()) if config.exists() else {}
    devices = {k: v['bluetooth'] for k, v in records.items() if k in ('iphone', 'ipad')}'''
        s,n=re.subn(pattern,replacement,s,count=1)
        if n!=1: sys.exit(f'{p}: multi-device mapping not found; no files changed')
        s=re.sub(r'(?m)^PHONE\s*=.*\n','',s,count=1)
        s=s.replace('if target == "disabled" or not body: return False','if target not in devices or not body: return False')
        s=s.replace('if target == "disabled": continue','if target not in devices: continue')
        if 'if target not in devices or not body: return False' not in s or 'if target not in devices: continue' not in s: sys.exit(f'{p}: unexpected relay layout')
    else:
        replacement='''import json
_config = Path.home() / '.config/iphone-mirror/devices.json'
_records = json.loads(_config.read_text()) if _config.exists() else {}
DEVICE_ROUTES = {(v['airplay'], v['model']): k for k, v in _records.items() if k in ('iphone', 'ipad')}'''
        s,n=re.subn(r'(?m)^DEVICE_ROUTES\s*=\s*\{[^\n]+\}\s*$',replacement,s,count=1)
        if n!=1: sys.exit(f'{p}: route map not found; no files changed')
    ast.parse(s,filename=str(p)); changes[p]=s
    print('Validated:',p.relative_to(root))
    if re.search(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b',s): sys.exit(f'{p}: additional literal MAC found; review before sharing')
if a.apply:
    for p,s in changes.items(): p.write_text(s)
    print('Release sources updated. Review git diff before committing.')
else: print('Dry run only. Repeat with --apply on the release copy.')
