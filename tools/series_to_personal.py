"""Перенести серию из «Подборки» в «Личное» (только личный профиль Facebook).

    python3 tools/series_to_personal.py <slug>        например nk-2026-12

Посты создаются в «Личном» один раз, с RU и KK, обложкой и PDF; исходные посты серии уходят в архив
(вернуть можно из «Библиотеки» → архив). Повторный запуск ничего не дублирует.
Пишет в живую базу data/studio.sqlite: запускать только по слову автора.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio.personal import PersonalPosts  # noqa: E402
from studio.store import Store  # noqa: E402


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    result = PersonalPosts(Store(ROOT / 'data' / 'studio.sqlite')).import_series(sys.argv[1])
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
