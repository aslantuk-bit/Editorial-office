import unittest
from studio import sources
class SourceTests(unittest.TestCase):
    def setUp(self): self.assertTrue(hasattr(sources,"extract_html"),"Source reader missing")
    def test_extracts_text_not_scripts(self):
        result=sources.extract_html('<html><head><title>Заголовок</title><style>.x{}</style></head><body><p>Правило</p><script>steal()</script><p>Другая строка</p></body></html>')
        self.assertIn("Правило",result["text"])
        self.assertNotIn("steal",result["text"])
        self.assertEqual(result["title"],"Заголовок")
    def test_rejects_private_urls_and_other_schemes(self):
        for url in ("http://127.0.0.1/x","http://[::1]/","http://192.168.1.5","file:///etc/passwd","https://user:pass@example.com","http://169.254.169.254","http://2130706433"):
            with self.subTest(url=url),self.assertRaises(ValueError): sources.validate_public_url(url)
    def test_feed_missing_date_stays_unknown_and_deduplicates(self):
        xml='<rss><channel><item><title>Тема</title><link>https://example.com/a</link></item><item><title>Тема</title><link>https://example.com/a</link></item></channel></rss>'
        result=sources.parse_feed(xml,"https://example.com/feed")
        self.assertEqual(len(result),1)
        self.assertIsNone(result[0]["published_at"])
    def test_atom_resolves_links(self):
        xml='<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Тема</title><link href="/a"/><updated>2026-11-23T10:00:00Z</updated></entry></feed>'
        self.assertEqual(sources.parse_feed(xml,"https://example.com/feed")[0]["url"],"https://example.com/a")

    def test_bounded_gzip_decode_accepts_real_compressed_pages(self):
        import gzip
        self.assertTrue(hasattr(sources,'decode_body'),'Bounded decompression missing')
        self.assertEqual(sources.decode_body(gzip.compress('Құқық'.encode()),'gzip'),'Құқық'.encode())
        with self.assertRaises(ValueError):sources.decode_body(gzip.compress(b'x'*(sources.MAX_BYTES+1)),'gzip')
    def test_reading_prefers_article_over_navigation_but_evidence_reader_is_unchanged(self):
        from unittest.mock import patch
        html='<html><title>Original article title</title><nav>Navigation menu and unrelated links</nav><article><p>'+('This is the original article paragraph. '*6)+'</p></article><footer>Privacy policy footer</footer></html>'
        with patch('studio.sources.fetch_public',return_value={'url':'https://example.org/story','text':html,'content_type':'text/html'}):
            full=sources.read_source('https://example.org/story')
            reading=sources.read_source('https://example.org/story',prefer_article=True)
        self.assertIn('Navigation menu',full['text']);self.assertNotIn('Navigation menu',reading['text']);self.assertNotIn('Privacy policy footer',reading['text']);self.assertIn('original article paragraph',reading['text'])

    def test_reading_handles_body_class_and_excludes_related_blocks(self):
        from unittest.mock import patch
        html='<nav>Outer navigation</nav><div class="entry-content"><div>Original article paragraph with enough text to read.</div><div class="related-stories">Unrelated recommendation</div><div>Final original paragraph with enough text.</div></div><footer>Privacy footer</footer>'
        with patch('studio.sources.fetch_public',return_value={'url':'https://example.org/story','text':html,'content_type':'text/html'}):
            reading=sources.read_source('https://example.org/story',prefer_article=True)
        self.assertNotIn('Outer navigation',reading['text']);self.assertNotIn('Unrelated recommendation',reading['text']);self.assertNotIn('Privacy footer',reading['text']);self.assertIn('Final original paragraph',reading['text'])
