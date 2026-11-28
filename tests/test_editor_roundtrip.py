import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / 'tools' / 'editor_roundtrip.py'
MJS = ROOT / 'tools' / 'editor-build' / 'roundtrip.mjs'


def run_export(db):
    return subprocess.run([sys.executable, str(TOOL), str(db)], capture_output=True, text=True)


def make_db(path, rows, revs=()):
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE materials (id TEXT, revision INTEGER, data TEXT)')
    con.execute('CREATE TABLE revisions (material_id TEXT, revision INTEGER, data TEXT)')
    for r in rows:
        con.execute('INSERT INTO materials VALUES (?,?,?)', r)
    for r in revs:
        con.execute('INSERT INTO revisions VALUES (?,?,?)', r)
    con.commit()
    con.close()


class ExportTest(unittest.TestCase):
    def test_exact_lines_and_historical(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'fresh.db')
            cur = json.dumps({'body': 'р', 'kk_body': 'қ', 'en_body': 'e'}, ensure_ascii=False)
            old = json.dumps({'body': 'old'})
            make_db(db, [('m1', 2, cur)], [('m1', 1, old)])
            before = sorted(os.listdir(d))
            res = run_export(db)
            self.assertEqual(res.returncode, 0, res.stderr)
            lines = [json.loads(x) for x in res.stdout.splitlines()]
            exp = [
                {'id': 'm1', 'revision': 2, 'field': 'body', 'text': 'р'},
                {'id': 'm1', 'revision': 2, 'field': 'kk_body', 'text': 'қ'},
                {'id': 'm1', 'revision': 2, 'field': 'en_body', 'text': 'e'},
                {'id': 'm1', 'revision': 1, 'field': 'body', 'text': 'old'},
                {'id': 'm1', 'revision': 1, 'field': 'kk_body', 'text': ''},
                {'id': 'm1', 'revision': 1, 'field': 'en_body', 'text': ''},
            ]
            self.assertEqual(lines, exp)
            self.assertEqual(sorted(os.listdir(d)), before)

    def test_explicit_null_fails(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'n.db')
            make_db(db, [('m1', 1, json.dumps({'body': None}))])
            res = run_export(db)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn('invalid text type', res.stderr)

    def test_missing_db_not_created(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'missing.db')
            res = run_export(db)
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(os.path.exists(db))


class NodeTest(unittest.TestCase):
    def run_node(self, text):
        return subprocess.run(['node', str(MJS)], input=text, capture_output=True, text=True)

    def test_malformed_never_prints_source(self):
        res = self.run_node('SECRET-SOURCE{bad\n')
        self.assertNotEqual(res.returncode, 0)
        self.assertNotIn('SECRET-SOURCE', res.stdout + res.stderr)

    def test_empty_input_fails(self):
        res = self.run_node('')
        self.assertNotEqual(res.returncode, 0)


if __name__ == '__main__':
    unittest.main()
