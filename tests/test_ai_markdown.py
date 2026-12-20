import unittest
from xml.etree import ElementTree

from services.ai_markdown import render_answer


class MarkdownTest(unittest.TestCase):
    def test_summary(self):
        text = ("Краткая выжимка [новости](https://habr.com/ru/articles/1122594/)\n\n"
                "- **Что произошло:** забастовка\n- **Сроки:** *декабрь*")
        self.assertEqual(render_answer(text), [
            'Краткая выжимка <a href="https://habr.com/ru/articles/1122594/">новости</a>\n\n'
            '• <b>Что произошло:</b> забастовка\n• <b>Сроки:</b> <i>декабрь</i>'
        ])

    def test_html_is_not_executed(self):
        result, = render_answer('<b>текст</b> [тест](tg://user?id=123) `**код**`')
        self.assertEqual(result, '&lt;b&gt;текст&lt;/b&gt; тест <code>**код**</code>')

    def test_structured_blocks(self):
        result, = render_answer("## Тема\n\n> цитата\n\n3. ~~первый~~\n4. второй")
        self.assertEqual(result, "<b>Тема</b>\n\n<blockquote>цитата</blockquote>\n\n"
                                 "3. <s>первый</s>\n4. второй")

    def test_links_and_fences_survive_splitting(self):
        for source, expected in [
            ("**[абвгдежз](https://example.org/?a=1&b=2)**", "абвгдежз"),
            ("```python\na < b and b > c\n```", "a < b and b > c"),
        ]:
            chunks = render_answer(source, 5)
            self.assertGreater(len(chunks), 1)
            roots = [ElementTree.fromstring(f"<root>{chunk}</root>") for chunk in chunks]
            self.assertEqual("".join("".join(root.itertext()) for root in roots), expected)
