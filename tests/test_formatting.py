import json
import subprocess
import sys
import unittest
from pathlib import Path

from studio.formatting import markdown_to_plain, markdown_to_telegram_html, visible_length


ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "markdown_cases.json"


class TelegramLengthTests(unittest.TestCase):
    def test_telegram_length_ignores_link_urls(self):
        from studio.formatting import telegram_visible_length
        link = "[ссылка](https://example.kz/" + "a" * 300 + ")"
        self.assertEqual(telegram_visible_length("б" * 4000 + link), 4000 + len("ссылка"))
        self.assertEqual(telegram_visible_length("**ж** &lt; <b>"), len("ж &lt; <b>"))

    def test_native_limit_counts_displayed_text(self):
        from studio.native import NativeClient
        from studio.delivery import DeliveryRejected
        sent = []
        def transport(host, path, token, payload=None, write=False):
            sent.append(path)
            if path.endswith('getMe'): return {'ok': True, 'result': {'id': 123, 'is_bot': True}}
            if path.endswith('getChat'): return {'ok': True, 'result': {'id': -100123, 'type': 'channel', 'title': 'К'}}
            if path.endswith('getChatMember'):
                return {'ok': True, 'result': {'status': 'administrator', 'can_post_messages': True, 'user': {'id': 123}}}
            return {'ok': True, 'result': {'message_id': 9, 'chat': {'id': -100123}}}
        client = NativeClient([{'id': 'a', 'platform': 'telegram', 'target': '-100123',
                                'verified': True, 'token': '123:abc'}], transport=transport)
        link = "[ссылка](https://example.kz/" + "a" * 300 + ")"
        client.create_post('a', 'telegram', "б" * 4000 + link, text_format='markdown')
        with self.assertRaises(DeliveryRejected):
            client.create_post('a', 'telegram', "б" * 4097, text_format='markdown')


class FormattingTests(unittest.TestCase):
    def assert_rendered(self, markdown, plain, telegram):
        self.assertEqual(markdown_to_plain(markdown), plain)
        self.assertEqual(markdown_to_telegram_html(markdown), telegram)
        self.assertEqual(visible_length(markdown), len(plain))

    def test_shared_editor_fixtures(self):
        cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for case in cases:
            with self.subTest(case=case["name"]):
                self.assert_rendered(case["markdown"], case["plain"], case["telegram"])

    def test_supported_syntax_is_removed_from_plain_text(self):
        self.assert_rendered(
            "## Title\n\n- **new** and ~~old~~\n- " r"[a \] b](https://example.kz)",
            "Title\n\n• new and old\n• a ] b (https://example.kz)",
            '<b>Title</b>\n\n• <b>new</b> and <s>old</s>\n'
            '• <a href="https://example.kz">a ] b</a>',
        )

    def test_unicode_is_preserved_and_visible_length_counts_code_points(self):
        self.assert_rendered(
            "👨‍👩‍👧 **Қазақ** 👍🏽",
            "👨‍👩‍👧 Қазақ 👍🏽",
            "👨‍👩‍👧 <b>Қазақ</b> 👍🏽",
        )
        self.assertEqual(visible_length("**ab**"), 2)

    def test_nested_marks_handle_adjacent_closing_delimiters(self):
        self.assert_rendered(
            "**bold *italic***, ~~old **bold**~~, *italic **bold***",
            "bold italic, old bold, italic bold",
            "<b>bold <i>italic</i></b>, <s>old <b>bold</b></s>, <i>italic <b>bold</b></i>",
        )

    def test_unpaired_stars_are_literal(self):
        for text in ("5*3 = 15", "5 * 3 = 15", "price ** without a pair"):
            with self.subTest(text=text):
                self.assert_rendered(text, text, text)

    def test_ascii_punctuation_escapes_cannot_turn_into_syntax(self):
        self.assert_rendered(
            r"\## Heading \<b\> \| \* \~ \& \! \\ \q \Ж" "\n" r"\> quote" "\n" r"\- item",
            "## Heading <b> | * ~ & ! \\ \\q \\Ж\n> quote\n- item",
            "## Heading &lt;b&gt; | * ~ &amp; ! \\ \\q \\Ж\n&gt; quote\n- item",
        )

    def test_literal_html_is_escaped_for_telegram(self):
        self.assert_rendered("a < b & c", "a < b & c", "a &lt; b &amp; c")
        self.assert_rendered(
            "<script>alert(1)</script> &amp;",
            "<script>alert(1)</script> &amp;",
            "&lt;script&gt;alert(1)&lt;/script&gt; &amp;amp;",
        )

    def test_unsupported_code_and_images_keep_inline_syntax_literal(self):
        source = "~~~\n## **code**\n~~~\n\n" + (
            "Here is `**code**` and ![**image**](https://example.kz/p.png)."
        )
        self.assert_rendered(source, source, source)

    def test_link_destination_balances_parentheses_and_escapes_attribute(self):
        self.assert_rendered(
            r'[**go**](https://example.kz/a(b)/c\(d\)?x=1&y=\"q\"&z=\&amp;).',
            'go (https://example.kz/a(b)/c(d)?x=1&y="q"&z=&amp;).',
            '<a href="https://example.kz/a(b)/c(d)?x=1&amp;y=&quot;q&quot;&amp;z=&amp;amp;">'
            '<b>go</b></a>.',
        )

    def test_unsafe_or_invalid_destinations_stay_literal(self):
        for url in (
            "javascript:alert(1)",
            "JaVaScRiPt:alert(1)",
            "data:text/html,example",
            "//example.kz",
            "https:///missing-host",
            "https://exa\x00mple.kz",
        ):
            with self.subTest(url=url):
                text = f"[go]({url})"
                self.assert_rendered(text, text, text)

    def test_trailing_url_punctuation_stays_outside_the_anchor(self):
        self.assert_rendered(
            'See ([site](http://example.kz)), then **read**.',
            "See (site (http://example.kz)), then read.",
            'See (<a href="http://example.kz">site</a>), then <b>read</b>.',
        )

    def test_quotes_and_paragraph_hard_breaks_keep_crlf(self):
        self.assert_rendered(
            "> **first\r\n> second**\r\n\r\n**one\r\ntwo**",
            "first\r\nsecond\r\n\r\none\r\ntwo",
            "<blockquote><b>first\r\nsecond</b></blockquote>\r\n\r\n<b>one\r\ntwo</b>",
        )

    def test_long_malformed_destinations_finish_within_timeout(self):
        # Every opener has a bracketed label and no closing URL parenthesis.
        # Rescanning the remaining input from each opener magnifies parser costs.
        program = """
from studio.formatting import markdown_to_plain, markdown_to_telegram_html

text = "[x](https://example.kz/(" * 1305
if markdown_to_plain(text) != text or markdown_to_telegram_html(text) != text:
    raise SystemExit("Malformed destinations changed the text")
"""
        result = subprocess.run(
            [sys.executable, "-c", program],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unsupported_blocks_stay_literal(self):
        for text in ('# **literal**', '#### **literal**',
                     '| A | **B** |\n| --- | --- |\n| x | ~~y~~ |', '    **code**'):
            with self.subTest(text=text):
                self.assert_rendered(text, text, text)

    def test_nested_lists_keep_indentation_without_markdown_markers(self):
        self.assert_rendered('- **a**\n  - *b*\n    - c\n- d',
                             '• a\n  • b\n    • c\n• d',
                             '• <b>a</b>\n  • <i>b</i>\n    • c\n• d')

    def test_math_operators_follow_editor_delimiter_flanking(self):
        self.assert_rendered('2*(3+4)*5', '2*(3+4)*5', '2*(3+4)*5')

    def test_supported_blocks_inside_quotes_and_list_breaks(self):
        self.assert_rendered('> ## Заголовок\n> - **пункт**', 'Заголовок\n• пункт',
                             '<blockquote><b>Заголовок</b>\n• <b>пункт</b></blockquote>')

    def test_marks_cross_a_list_item_hard_break(self):
        self.assert_rendered('- **один\n  два**', '• один\n  два', '• <b>один\n  два</b>')

    def test_unmatched_parenthesis_in_link_label_is_not_a_destination(self):
        self.assert_rendered('[суд (решение](https://example.kz)',
                             'суд (решение (https://example.kz)',
                             '<a href="https://example.kz">суд (решение</a>')
