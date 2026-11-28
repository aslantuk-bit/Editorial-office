import tempfile, unittest
import sqlite3
from pathlib import Path
from studio import store

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        factory = getattr(store, "Store", lambda p: None)
        self.db = factory(Path(self.tmp.name) / "studio.db")
        self.assertIsNotNone(self.db, "Persistent editorial store is missing")
    def tearDown(self):
        if self.db: self.db.close()
        self.tmp.cleanup()
    def test_persists_unicode_across_reopen(self):
        m = self.db.create("Право и код", "technology", "Ёжик — Қазақстан")
        self.db.close()
        self.db = store.Store(Path(self.tmp.name)/"studio.db")
        self.assertEqual(self.db.get(m["id"])["body"], "Ёжик — Қазақстан")
    def test_conflicting_edit_cannot_overwrite(self):
        m = self.db.create("Тема", "life")
        self.db.revise(m["id"], 1, {"body":"Первая правка"})
        with self.assertRaises(store.Conflict): self.db.revise(m["id"],1,{"body":"Старая вкладка"})
        self.assertEqual(self.db.get(m["id"])["body"], "Первая правка")
    def test_unready_cannot_be_approved(self):
        m=self.db.create("Тема","life")
        with self.assertRaises(ValueError): self.db.review(m["id"],1,"approve")
    def test_edit_invalidates_approval_and_preserves_history(self):
        m=self.db.create("Тема","life","Текст")
        m=self.db.save_result(m["id"],1,{},{"status":"ready_for_review","findings":[]})
        m=self.db.review(m["id"],m["revision"],"approve","Проверил")
        self.assertEqual(m["status"],"approved")
        m=self.db.revise(m["id"],m["revision"],{"body":"Изменённый текст"})
        self.assertEqual(m["status"],"draft")
        self.assertIsNone(m["approved_revision"])
        self.assertEqual(self.db.history(m["id"])[0]["snapshot"]["body"],"Текст")
    def test_source_change_invalidates_claim_verdicts(self):
        m=self.db.create("Тема","life")
        m=self.db.revise(m["id"],1,{"claims":[{"id":"c","verdict":"supported"}]})
        m=self.db.revise(m["id"],m["revision"],{"sources":[{"id":"s","text":"Новая редакция"}]})
        self.assertEqual(m["claims"][0]["verdict"],"unchecked")
    def test_rejects_arbitrary_fields(self):
        m=self.db.create("Тема","life")
        with self.assertRaises(ValueError): self.db.revise(m["id"],1,{"status":"approved"})
    def test_database_connections_close_after_transaction(self):
        with self.db.connect() as con:
            con.execute("SELECT 1")
        with self.assertRaises(sqlite3.ProgrammingError):
            con.execute("SELECT 1")

