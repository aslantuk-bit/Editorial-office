# Сборка редактора

Пересборка офлайн-пакета редактора: `cd tools/editor-build && npm ci && node build.mjs`. Результат (`static/vendor/editor-kit.js`, `editor-kit.css`, `LICENSES.txt`) коммитится в репозиторий; `node_modules/` в репозиторий не попадает.
