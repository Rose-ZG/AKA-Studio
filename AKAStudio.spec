# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import os

resources = [('mission.py', '.'), ('agent.py', '.'), ('logo.ico', '.'), ('starry_wifi.py', '.')]
resources.extend((str(f),'assets/ui') for f in Path('assets/ui').glob('*.png'))
if Path('aka-infer-worker').is_file():
    resources.append(('aka-infer-worker', '.'))
for image in (Path('assets') / 'robot').glob('*'):
    if image.is_file():
        resources.append((str(image), 'assets/robot'))
a = Analysis(['app.py'], pathex=[], binaries=[('native/rover.dll','native')], datas=resources,
             hiddenimports=[], hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=[], noarchive=False)
pyz = PYZ(a.pure)
options = dict(name='AKAStudio', debug=False, strip=False, upx=False,
               console=False, icon=['logo.ico'])
if os.environ.get('AKA_FAST_BUILD')=='1':
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **options)
    collection = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='AKAStudio')
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], **options)
