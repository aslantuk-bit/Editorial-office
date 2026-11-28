#!/usr/bin/env python3
"""Read-only export of editor text fields as JSON lines. Writes nothing to disk."""
import json
import sqlite3
import sys
from pathlib import Path

FIELDS = ('body', 'kk_body', 'en_body')


def fail(message):
    print(message, file=sys.stderr)
    sys.exit(1)


def emit(row_id, revision, encoded):
    try:
        data = json.loads(encoded)
    except (TypeError, ValueError):
        fail('invalid JSON in record %s' % row_id)
    if not isinstance(data, dict):
        fail('invalid record %s' % row_id)
    for field in FIELDS:
        value = data.get(field, '')
        if not isinstance(value, str):
            fail('invalid text type in %s revision %s field %s' % (row_id, revision, field))
        print(json.dumps({'id': row_id, 'revision': revision, 'field': field, 'text': value}, ensure_ascii=False))


def main(argv):
    if len(argv) != 2:
        fail('usage: editor_roundtrip.py DB_PATH')
    uri = Path(argv[1]).resolve().as_uri() + '?mode=ro'
    try:
        con = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        fail('cannot open database read-only')
    try:
        for row_id, revision, encoded in con.execute('SELECT id, revision, data FROM materials ORDER BY id'):
            emit(row_id, revision, encoded)
        for row_id, revision, encoded in con.execute('SELECT material_id, revision, data FROM revisions ORDER BY material_id, revision'):
            emit(row_id, revision, encoded)
    except sqlite3.Error:
        fail('database read failed')
    finally:
        con.close()


if __name__ == '__main__':
    main(sys.argv)
