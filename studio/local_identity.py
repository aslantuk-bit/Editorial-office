"""Install-specific names stay out of the source tree.

data/local.json (never tracked) may override the macOS service label, the Dock launcher
bundle ID and the author's name shown in the interface, e.g.
{"service_label": "org.example.editorial-studio", "author_name": "Имя"}.
Changing the service label after keys were saved hides those keys from the app, so an
existing install keeps its label in this file.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {'service_label': 'local.editorial-studio', 'dock_app_id': 'local.editorial-launcher', 'author_name': ''}


def local_identity(root=ROOT):
    try:
        data = json.loads((Path(root) / 'data' / 'local.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {key: data[key].strip() if isinstance(data.get(key), str) and data[key].strip() else value
            for key, value in DEFAULTS.items()}
