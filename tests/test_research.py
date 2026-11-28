import unittest
from datetime import datetime,timezone
from studio import research

class ResearchTests(unittest.TestCase):
    def setUp(self): self.assertTrue(hasattr(research,"discover"),"Research intake missing")
    def test_monday_window_is_72_hours(self):
        now=datetime(2026,11,23,9,tzinfo=timezone.utc)
        items=[{"title":"Пятница","url":"https://example.com/a","published_at":"2026-11-20T12:00:00+00:00"},{"title":"Старое","url":"https://example.com/b","published_at":"2026-11-19T12:00:00+00:00"}]
        result=research.filter_candidates(items,now)
        self.assertEqual([c["title"] for c in result],["Пятница"])
    def test_unknown_dates_are_not_fresh_and_urls_deduplicate(self):
        now=datetime(2026,11,24,9,tzinfo=timezone.utc)
        item={"title":"Нет даты","url":"https://example.com/a","published_at":None}
        result=research.filter_candidates([item,item],now)
        self.assertEqual(len(result),1);self.assertEqual(result[0]["freshness"],"unknown")
    def test_empty_source_list_does_not_invent_topics(self):
        self.assertEqual(research.discover([])["candidates"],[])
    def test_unread_feed_has_coverage_error(self):
        result=research.discover(["file:///etc/passwd"])
        self.assertEqual(result["coverage"][0]["status"],"unread")
        self.assertEqual(result["candidates"],[])

