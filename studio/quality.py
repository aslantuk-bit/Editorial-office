"""Narrow checks for visible editorial defects; source meaning needs review."""
import re


LANGUAGES = {"body": "RU", "kk_body": "KK", "en_body": "EN"}
OMISSION = re.compile(r"[…⋯︙]|\.\s*\.\s*\.")
# Interpret escaped line breaks only between prose sentences. A path, a JSON
# string example or an inline code literal can legitimately contain a backslash.
ESCAPED_LINE = r"(?:\\r\\n|\\n)"
ESCAPED_BREAK = re.compile(
    # A single marker must follow end punctuation. Two markers can also
    # follow an unpunctuated heading.
    rf"(?:(?<=[.!?…»”])[ \t]*{ESCAPED_LINE}|(?<=\w)[ \t]*{ESCAPED_LINE}[ \t]*{ESCAPED_LINE})"
    rf"(?:[ \t]*{ESCAPED_LINE})*[ \t]*(?=[«“A-ZА-ЯЁӘҒҚҢӨҰҮҺІ0-9])"
)
CODE = re.compile(r"(```[\s\S]*?(?:```|$)|`[^`\n]*`)")
QUOTED = re.compile(r'«[^«»]*»|“[^“”]*”|"[^"\n]*"')
# Common Russian grammatical phrases are suspicious in Kazakh narrative.
# Original-language quotations, product names and ordinary loanwords are valid.
RUSSIAN_PHRASE = re.compile(
    r"\b(?:в соответствии с|в связи с тем|в том числе|в результате чего|"
    r"вступает в силу|на основании того|по мнению экспертов)\b", re.I
)
# A Russian modifier inside a purported Kazakh translation also needs attention.
MIXED_MODIFIER = re.compile(
    r"\b(?:серь[её]з(?:ный|ная|ное|ные)?|действующий|является)\s+"
    r"[а-яёәғқңөұүһі]*[әғқңөұүһі][а-яёәғқңөұүһі]*\b", re.I
)
ALPHABETIC_WORD = re.compile(r"[^\W\d_]{2,}", re.UNICODE)
EXPECTED_SCRIPT = {
    "RU": re.compile("[а-яё]", re.I),
    "KK": re.compile("[а-яёәғқңөұүһі]", re.I),
    "EN": re.compile("[a-z]", re.I | re.ASCII),
}
FULL_READING = re.compile(
    r"(?:^|[.!?]\s+)(?:мы (?:изучили|прочитали|проверили) полный текст|"
    r"we (?:have )?(?:reviewed|read|examined) the (?:(?:full|entire) text of (?:the|this) document|entire document)|"
    r"біз құжаттың толық мәтінін (?:оқыдық|тексердік))\b", re.I | re.M
)
UNRESOLVED_REVIEW = re.compile(
    r"(?:^[ \t]*(?:[-*+•][ \t]+)?|[.!?]\s+)(?:не удалось (?:подтвердить|проверить|установить)|"
    r"требуется (?:уточнить|подтвердить|проверить)|нужна (?:проверка|сверка) перевода|"
    r"(?:unable to|could not) (?:verify|confirm))\b", re.I | re.M
)


def quote_pattern(quote, *, flexible_spaces=False):
    """Match the same lexical span for evidence lookup and whitespace repair."""
    if flexible_spaces:
        quote = quote.strip()
        content = r"\s+".join(re.escape(word) for word in quote.split())
    else:
        content = re.escape(quote)
    # A clipped prefix, including negation in a hyphenated word, can reverse
    # the assertion. A quote may legitimately begin or end with punctuation.
    word = r"[\w\u0300-\u036f]"
    joiner = r"[-‐‑'’]"
    left = rf"(?<!{word})(?<!{word}{joiner})" if re.match(word, quote[:1]) else ""
    right = rf"(?!{word})(?!{joiner}{word})" if re.match(word, quote[-1:]) else ""
    return re.compile(left + content + right)


def repaired_paragraphs(text):
    parts = CODE.split(text)
    for index in range(0, len(parts), 2):
        parts[index] = ESCAPED_BREAK.sub("\n\n", parts[index])
    return "".join(parts)


def repair_generated_draft(material):
    """One local formatting pass, only before the generated draft is first saved."""
    repaired = []
    for field, language in LANGUAGES.items():
        original = material[field]
        formatted = repaired_paragraphs(original.replace("\r\n", "\n").replace("\r", "\n"))
        if formatted != original:
            material[field] = formatted
            repaired.append(f"Нормализованы переводы строк ({language}).")
    sources = {s.get("id"): s for s in material["sources"]}
    for claim in material["claims"]:
        for ref in claim["evidence"]:
            source = sources.get(ref["source_id"])
            if not source or source.get("read_status") not in ("read", "supplied"):
                continue
            text = source.get("text", "")
            quote = ref["quote"]
            if not 5 <= len(quote.strip()) <= 800 or OMISSION.search(quote) or quote_pattern(quote).search(text):
                continue
            # Recover only a unique span with identical letters, case, words
            # and punctuation. Never expand an omission or substitute sources.
            pattern = quote_pattern(quote, flexible_spaces=True)
            match = pattern.search(text)
            if match and not pattern.search(text, match.start() + 1):
                ref["quote"] = match.group()
                repaired.append(f"В цитате {claim['id']} ({ref['source_id']}) восстановлены пробелы источника.")
    return list(dict.fromkeys(repaired))


def quality_issues(material):
    texts = [material.get(field, "") for field in LANGUAGES]
    for language, body in zip(LANGUAGES.values(), texts):
        if repaired_paragraphs(body) != body:
            yield "paragraph_break", f"В версии {language} напечатан код перевода строки. Вставьте абзац."
        narrative = QUOTED.sub(" ", " ".join(CODE.split(body)[::2]))
        if len(ALPHABETIC_WORD.findall(narrative)) >= 12 and not EXPECTED_SCRIPT[language].search(narrative):
            yield "language_script", f"В тексте {language} отсутствуют буквы ожидаемого алфавита. Проверьте язык версии."
    kk = material.get("kk_body", "")
    kk_prose = " ".join(CODE.split(kk)[::2])
    untranslated = RUSSIAN_PHRASE.search(QUOTED.sub(" ", kk_prose)) or MIXED_MODIFIER.search(kk_prose)
    if untranslated:
        yield "language_kk", f"Проверьте русский фрагмент в казахской фразе «{untranslated.group()}»."
    # Only flag complete duplication over a full sentence's worth of words.
    for i, body in enumerate(texts):
        if len(body.split()) >= 8 and any(body.split() == other.split() for other in texts[:i]):
            yield "language_copy", "Две языковые версии дословно совпадают. Проверьте адаптацию."
            break
    read_sources = [s for s in material.get("sources", []) if isinstance(s, dict) and s.get("read_status") in ("supplied", "read")]
    if read_sources and all(s.get("is_excerpt") is True for s in read_sources):
        for body in texts:
            prose = QUOTED.sub(" ", " ".join(CODE.split(body)[::2]))
            if FULL_READING.search(prose):
                yield "excerpt_scope", "Текст сообщает о проверке полного документа, но в пакете прочитаны только фрагменты."
                break
