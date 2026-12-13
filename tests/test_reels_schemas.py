import importlib
import pkgutil
import unittest

import studio.reels
from studio import morning

UNSUPPORTED = ('minimum', 'maximum', 'pattern', 'minLength', 'maxLength', 'minItems', 'maxItems', 'oneOf', 'allOf')


def reels_schemas():
    found = {}
    for info in pkgutil.iter_modules(studio.reels.__path__):
        mod = importlib.import_module(f'studio.reels.{info.name}')
        for name, value in vars(mod).items():
            if name.endswith('_SCHEMA') and isinstance(value, dict):
                found[f'{info.name}.{name}'] = value
    found['morning.TRANSLATE_SCHEMA'] = morning.TRANSLATE_SCHEMA      # им переводится подпись ролика
    return found


def walk(node, path, problems):
    if isinstance(node, dict):
        if node.get('type') == 'object' and node.get('additionalProperties') is not False:
            problems.append(f'{path}: нет additionalProperties: false')
        props = node.get('properties')
        if node.get('type') == 'object' and isinstance(props, dict) and set(node.get('required') or []) != set(props):
            problems.append(f'{path}: необязательные поля {sorted(set(props) - set(node.get("required") or []))}')
        for key in UNSUPPORTED:
            if key in node and key != 'properties':
                problems.append(f'{path}: неподдерживаемое {key}')
        for key, value in node.items():
            if key == 'properties' and isinstance(value, dict):
                for name, sub in value.items():
                    walk(sub, f'{path}.{name}', problems)
            else:
                walk(value, f'{path}.{key}', problems)
    elif isinstance(node, list):
        for i, sub in enumerate(node):
            walk(sub, f'{path}[{i}]', problems)


class SchemaTests(unittest.TestCase):
    def test_every_object_forbids_extra_properties(self):
        schemas = reels_schemas()
        self.assertIn('script.SCRIPT_SCHEMA', schemas)
        problems = []
        for name, schema in schemas.items():
            walk(schema, name, problems)
        self.assertEqual(problems, [])


class CleanParamsTests(unittest.TestCase):
    def test_empty_values_dropped(self):
        from studio.reels.script import clean_params, SCRIPT_SCHEMA
        params = SCRIPT_SCHEMA['properties']['scenes']['items']['properties']['params']
        self.assertEqual(set(params['required']), set(params['properties']))
        full = {k: ('' if k not in ('highlight', 'highlight_ru', 'highlight_kk', 'rows') else []) for k in params['properties']}
        full.update(value='10 МРП', label='штраф', highlight=['штраф'])
        script = {'scenes': [{'type': 'number', 'screen': 'a', 'voice': 'b', 'params': full}, {'type': 'hook', 'screen': 'x', 'voice': 'y', 'params': dict.fromkeys(full, '')}], 'caption': 'c'}
        out = clean_params(script)
        self.assertEqual(out['scenes'][0]['params'], {'value': '10 МРП', 'label': 'штраф', 'highlight': ['штраф']})
        self.assertEqual(out['scenes'][1]['params'], {})

    def test_write_script_normalises_model_answer(self):
        from studio.reels import script as sm
        answer = {'scenes': [{'type': 'hook', 'screen': 'Штраф?', 'voice': 'Штраф?', 'params': dict.fromkeys(sm.PARAM_KEYS, '')}], 'caption': 'Подробно — в посте в профиле'}
        real = sm.ask
        sm.ask = lambda *a, **k: answer
        try:
            got = sm.write_script({'title': 't', 'body': 'b'}, [], sleep=lambda s: None)
        finally:
            sm.ask = real
        self.assertEqual(got['scenes'][0]['params'], {})
