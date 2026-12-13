import tempfile
import unittest
from pathlib import Path

from studio.reels.store import ReelStore
from studio.store import Conflict, Store


class ReelStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data' / 'db')
        self.reels = ReelStore(self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_get_roundtrip(self):
        self.assertIsNone(self.reels.get('pick', 'a1'))
        reel = self.reels.create('pick', 'a1')
        self.assertEqual(reel['status'], 'empty')
        self.assertEqual(reel['revision'], 1)
        self.assertEqual(reel['deliveries'], {})
        self.assertEqual(self.reels.get('pick', 'a1'), reel)
        self.assertEqual(self.reels.all(), [reel])
        self.reels.delete('pick', 'a1')
        self.assertIsNone(self.reels.get('pick', 'a1'))

    def test_create_on_existing_conflicts_and_delete_removes_folder(self):
        self.reels.create('pick', 'a1')
        with self.assertRaises(Conflict):
            self.reels.create('pick', 'a1')
        d = self.reels.dir('pick', 'a1')
        (d / 'final.mp4').write_bytes(b'x')
        other = self.reels.dir('pick', 'a2')
        self.reels.delete('pick', 'a1')
        self.assertFalse(d.exists())
        self.assertTrue(other.is_dir())
        self.assertTrue(d.parent.is_dir())
        self.reels.delete('pick', 'a1')                 # повторное удаление не падает
        self.assertEqual(self.reels.create('pick', 'a1')['status'], 'empty')

    def test_revision_conflict(self):
        self.reels.create('pick', 'a1')
        r = self.reels.set_script('pick', 'a1', 1, {'scenes': []})
        self.assertEqual(r['revision'], 2)
        with self.assertRaises(Conflict):
            self.reels.set_script('pick', 'a1', 1, {'scenes': [1]})

    def test_delivery_does_not_bump_revision(self):
        self.reels.create('personal', 'p1')
        self.reels.set_script('personal', 'p1', 1, {'x': 1})
        r = self.reels.set_delivery('personal', 'p1', 'telegram', {'ok': True})
        self.assertEqual(r['revision'], 2)
        self.assertEqual(r['deliveries']['telegram'], {'ok': True})
        r = self.reels.set_built('personal', 'p1', {'script_revision': 2})
        self.assertEqual(r['revision'], 2)
        r = self.reels.set_status('personal', 'p1', 'failed', error='boom')
        self.assertEqual((r['revision'], r['error']), (2, 'boom'))

    def test_stale_detection(self):
        self.reels.create('pick', 'a1')
        self.reels.set_script('pick', 'a1', 1, {'a': 1})
        self.reels.set_script('pick', 'a1', 2, {'a': 2})
        reel = self.reels.set_built('pick', 'a1', {'script_revision': 2})
        self.assertEqual(reel['revision'], 3)
        self.assertTrue(ReelStore.stale(reel))
        reel = self.reels.set_built('pick', 'a1', {'script_revision': 3})
        self.assertFalse(ReelStore.stale(reel))
        self.assertFalse(ReelStore.stale(self.reels.create('pick', 'b')))

    def test_status_validation(self):
        self.reels.create('pick', 'a1')
        for s in ('waiting_date', 'planned'):
            self.assertEqual(self.reels.set_status('pick', 'a1', s)['status'], s)
        with self.assertRaises(ValueError):
            self.reels.set_status('pick', 'a1', 'bogus')

    def test_dir_inside_data(self):
        d = self.reels.dir('pick', 'a1')
        self.assertEqual(d, Path(self.tmp.name) / 'data' / 'reels' / 'pick-a1')
        self.assertTrue(d.is_dir())

    def test_dir_rejects_traversal(self):
        for kind, owner in (('pick', '../x'), ('pick', 'a/b'), ('pick', ''), ('pick', '..'),
                            ('evil', 'a1'), ('pick', 'a\\b')):
            with self.assertRaises(ValueError, msg=(kind, owner)):
                self.reels.dir(kind, owner)
        with self.assertRaises(ValueError):
            self.reels.create('bad', 'a1')
        with self.assertRaises(ValueError):
            self.reels.get('pick', '../x')
        self.assertFalse((Path(self.tmp.name) / 'x').exists())


if __name__ == '__main__':
    unittest.main()
