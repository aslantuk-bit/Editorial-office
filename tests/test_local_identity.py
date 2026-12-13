import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from studio import local_identity as li

ROOT = Path(__file__).resolve().parents[1]


class LocalIdentityTests(unittest.TestCase):
    def setUp(self):
        self.old = os.environ.pop(li.DATA_ENV, None)

    def tearDown(self):
        os.environ.pop(li.DATA_ENV, None)
        if self.old is not None:
            os.environ[li.DATA_ENV] = self.old

    def test_reads_from_data_dir_of_the_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'local.json').write_text(json.dumps({'service_label': 'org.test.keys', 'author_name': ' Имя '}), 'utf-8')
            os.environ[li.DATA_ENV] = tmp
            got = li.local_identity()
        self.assertEqual((got['service_label'], got['author_name']), ('org.test.keys', 'Имя'))

    def test_falls_back_to_code_root_and_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ[li.DATA_ENV] = tmp          # там файла нет: берётся data/ рядом с кодом (прежнее поведение)
            self.assertEqual(li.local_identity(), li.local_identity(li.ROOT))

    def test_explicit_root_keeps_old_meaning(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'data').mkdir()
            (Path(tmp) / 'data' / 'local.json').write_text('{"service_label": "x.y"}', 'utf-8')
            os.environ[li.DATA_ENV] = '/nonexistent'
            self.assertEqual(li.local_identity(tmp)['service_label'], 'x.y')

    def test_bad_json_gives_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'local.json').write_text('[1]', 'utf-8')
            os.environ[li.DATA_ENV] = tmp
            self.assertEqual(li.local_identity()['service_label'], li.DEFAULTS['service_label'])

    def test_service_constant_uses_env_at_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'local.json').write_text('{"service_label": "org.test.keys2"}', 'utf-8')
            out = subprocess.run([sys.executable, '-c', 'from studio.credentials import SERVICE; print(SERVICE)'], cwd=ROOT,
                                 env={**os.environ, li.DATA_ENV: tmp}, capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), 'org.test.keys2', out.stderr)
