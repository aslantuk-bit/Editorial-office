import unittest
from studio import export
class ExportTests(unittest.TestCase):
    def setUp(self): self.assertTrue(hasattr(export,"export_markdown"),"Markdown export missing")
    def test_export_contains_both_languages_provenance_and_status(self):
        m={"id":"abc","revision":3,"title":"Учебный текст","category":"technology","status":"blocked","body":"Русский","en_body":"English","angle":"Вопрос","sources":[{"id":"s","title":"Источник","url":"https://example.com","provenance":"user","authority":"primary","text":"Фрагмент"}],"claims":[],"report":{"findings":[{"message":"Проверить"}],"method":"Самопроверка"},"notes":"","review_note":""}
        text=export.export_markdown(m,[])
        for part in ("Русский","English","user","blocked","Проверить"): self.assertIn(part,text)

