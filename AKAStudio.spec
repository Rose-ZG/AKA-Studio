# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

resources = [('mission.py', '.'), ('agent.py', '.'), ('logo.ico', '.'), ('starry_wifi.py', '.')]
if Path('aka-infer-worker').is_file():
    resources.append(('aka-infer-worker', '.'))
for image in (Path('assets') / 'robot').glob('*'):
    if image.is_file():
        resources.append((str(image), 'assets/robot'))
a = Analysis(['app.py'], pathex=[], binaries=[], datas=resources,
             hiddenimports=[], hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=[], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='AKAStudio',
          debug=False, strip=False, upx=True, console=False, icon=['logo.ico'])
