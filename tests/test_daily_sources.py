import unittest
from studio import sources
class DailySourceTests(unittest.TestCase):
    def test_links_are_actual_public_links_and_deduplicated(self):
        self.assertTrue(hasattr(sources,'extract_links'),'Source hyperlink discovery missing')
        html='<article><a href="/act">Текст акта</a><a href="/act">Повтор</a><a href="http://127.0.0.1/secret">Частный</a><a href="javascript:alert(1)">Код</a></article>'
        result=sources.extract_links(html,'https://example.com/news')
        self.assertEqual(result,[{'url':'https://example.com/act','title':'Текст акта'}])


    def test_article_and_late_body_sources_survive_navigation(self):
        nav=''.join(f'<a href="/nav/{i}">Menu {i}</a>' for i in range(120))
        html=f'<header><nav>{nav}</nav></header><main><article><a href="https://official.example/act">Act</a></article></main><a href="https://law.example/legal">Legal text</a><footer>{nav}</footer>'
        result=sources.extract_links(html,'https://example.com/news')
        self.assertEqual(len(result),80)
        self.assertEqual([r['url'] for r in result[:2]],['https://official.example/act','https://law.example/legal'])

    def test_external_article_sources_precede_internal_article_navigation(self):
        html='<article>'+''.join(f'<a href="/related/{i}">Related</a>' for i in range(100))+'<a href="https://source.example/report">Report</a></article>'
        self.assertEqual(sources.extract_links(html,'https://example.com/story')[0]['url'],'https://source.example/report')

    def test_link_discovery_is_bounded(self):
        html='<nav>'+''.join(f'<a href="/nav/{i}">Menu</a>' for i in range(2000))+'</nav><article><a href="https://source.example/late">Late</a></article>'
        reader=sources.LinkReader('https://example.com/story');reader.feed(html)
        self.assertLessEqual(len(reader.seen),2000)
        self.assertNotIn('https://source.example/late',[r['url'] for r in sources.extract_links(html,'https://example.com/story')])

    def test_navigation_duplicate_can_be_promoted_by_body_context(self):
        html='<aside><a href="https://source.example/act">Menu</a></aside><article><a href="https://source.example/act">'+('Text '*1000)+'</a></article>'
        result=sources.extract_links(html,'https://example.com/story')
        self.assertEqual(len(result),1)
        self.assertTrue(result[0]['title'].startswith('Text'))
        self.assertLessEqual(len(result[0]['title']),180)
