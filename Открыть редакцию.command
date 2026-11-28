#!/bin/zsh
cd "$(dirname "$0")" || exit 1
python3 - <<'PY'
from pathlib import Path
from urllib.request import urlopen
import json, subprocess, sys, webbrowser
root=Path.cwd();data=root/'data';data.mkdir(exist_ok=True)
try:
    health=json.load(urlopen('http://127.0.0.1:6420/api/health',timeout=2))
    if health.get('app')!='editorial-studio':raise ValueError('Порт занят')
    token=(data/'session.key').read_text().strip()
    webbrowser.open('http://127.0.0.1:6420/#access='+token)
except Exception:
    with (data/'server.log').open('ab') as log:
        subprocess.Popen([sys.executable,'run.py','--open'],cwd=root,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
PY

