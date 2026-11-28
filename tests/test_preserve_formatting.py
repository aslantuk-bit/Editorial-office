import unittest

from studio.pipeline import PREPARE, REVIEW
from studio.quality import quality_issues

SENTENCE = "Если в тексте есть оформление Markdown (жирный, списки, заголовки), сохрани его; нового не добавляй."

RU = "Предприниматель получил уведомление о проверке и решил выяснить, какие сроки применяются в Казахстане. Он внимательно прочитал норму, сопоставил её с договором и записал вопросы юристу. Вывод ограничен представленным источником и не распространяется на другие юрисдикции."
KK = "Кәсіпкер тексеру туралы хабарлама алып, Қазақстанда қандай мерзімдер қолданылатынын анықтауға шешім қабылдады. Ол нормасын мұқият оқып, шартпен салыстырды және заңгерге сұрақтарын жазып алды. Қорытынды берілген дереккөзбен шектеледі және басқа юрисдикцияларға таралмайды."
EN = "An entrepreneur received a notice about an inspection and decided to find out which deadlines apply in Kazakhstan. He carefully read the rule, compared it with the contract and wrote down questions for a lawyer. The conclusion is limited to the supplied source and does not extend to other jurisdictions."


def issues(material):
    return sorted(quality_issues(material))


def marked(text):
    parts = text.split(". ")
    return "## " + parts[0] + ".\n\n**" + parts[1] + ".**\n\n- " + ". ".join(parts[2:])


class PreserveFormattingTests(unittest.TestCase):
    def test_prompts_contain_sentence_once(self):
        self.assertEqual(PREPARE.count(SENTENCE), 1)
        self.assertEqual(REVIEW.count(SENTENCE), 1)

    def test_markdown_adds_no_quality_findings(self):
        plain = {"body": RU, "kk_body": KK, "en_body": EN}
        formatted = {"body": marked(RU), "kk_body": marked(KK), "en_body": marked(EN)}
        self.assertEqual(issues(plain), [])
        self.assertEqual(issues(formatted), issues(plain))
        self.assertTrue(set(issues(formatted)) <= set(issues(plain)))
        for field in formatted:
            self.assertIn("**", formatted[field])
            self.assertIn("\n- ", formatted[field])
            self.assertIn("## ", formatted[field])


if __name__ == "__main__":
    unittest.main()
