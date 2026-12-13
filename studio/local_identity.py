"""Install-specific names stay out of the source tree.

data/local.json (never tracked; taken from the --data directory the service runs with) may override the macOS service label, the Dock launcher
bundle ID, the author's name shown in the interface and the channel name printed on reels, e.g.
{"service_label": "org.example.editorial-studio", "author_name": "Имя", "brand_label": "Канал"}.
Changing the service label after keys were saved hides those keys from the app, so an
existing install keeps its label in this file.
"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {'service_label': 'local.editorial-studio', 'dock_app_id': 'local.editorial-launcher', 'author_name': '', 'brand_label': ''}


DATA_ENV = 'EDITORIAL_DATA_DIR'


def _candidates(root):
    """Где искать local.json: каталог данных, с которым запущена служба (run.py --data кладёт его в
    EDITORIAL_DATA_DIR), затем data/ рядом с кодом — как было раньше."""
    if root is not None:
        return [Path(root) / 'data' / 'local.json']
    found = []
    if os.environ.get(DATA_ENV):
        found.append(Path(os.environ[DATA_ENV]) / 'local.json')
    found.append(ROOT / 'data' / 'local.json')
    return found


def local_identity(root=None):
    data = {}
    for path in _candidates(root):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            break
        except (OSError, ValueError):
            continue
    if not isinstance(data, dict):
        data = {}
    return {key: data[key].strip() if isinstance(data.get(key), str) and data[key].strip() else value
            for key, value in DEFAULTS.items()}
