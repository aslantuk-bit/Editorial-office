"""Положить готовую серию постов в Редакцию (внизу «Подборки»).

    python3 tools/import_series.py <папка>/seriya.json

seriya.json: slug, title, note, langs, posts[order, when, title, body, cover, attachment?];
cover и attachment указаны относительно папки файла. Повторный запуск уже созданные посты не трогает.
Пишет в живую базу data/studio.sqlite: запускать только по слову автора.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio.series import import_series  # noqa: E402
from studio.store import Store  # noqa: E402


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    spec_path = Path(sys.argv[1]).resolve()
    spec = json.loads(spec_path.read_text(encoding='utf-8'))
    result = import_series(Store(ROOT / 'data' / 'studio.sqlite'), spec, spec_path.parent)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
