import test from "node:test";
import assert from "node:assert/strict";

import { readFileSync } from "node:fs";
import {
  richSchema,
  plainSchema,
  openText,
  writeText,
  visibleText,
  wordCount,
} from "../static/editor/markdown.js";

const ROUND_TRIP_CASES = [
  "",
  "a",
  "a\n\nb",
  "a\n\n\nb",
  "a\nb",
  "\n\nвступление",
  "конец\n",
  "a\r\nb\r\n\r\nc",
  "  отступ\tтаб",
  "**не жирный** и *звёздочки*",
  "1) пункт\n- пункт",
  "🙂👍🏽👨‍👩‍👧 Қазақстан",
  // all-whitespace
  " ",
  "   ",
  "\n",
  "\n\n",
  "\t\r\n \n\n\t",
  // leading + trailing CRLF / tabs
  "\r\n\tтекст\r\n\t",
  "\t\ta\r\n\r\nb\t\t",
  "\r\n\r\nа\r\nб\r\n\r\n",
  // repeated blank lines
  "a\n\n\n\n\nb",
  "a\n\n\n\nb\n\n\nc",
  "a\n\n\n\n\n\n",
  "\n\n\n\na\n\n\n\nb\n\n\n\n",
  // literal markdown must stay literal
  "# Заголовок\n\n> цитата\n\n```\nкод\n```",
  "__жирный__ `код` [ссылка](http://example.com) ![img](x.png)",
  "* a\n* b\n\n1. c\n2. d\n\n---\n\n| a | b |",
  "\\*экранировано\\* &amp; <b>тег</b>",
  // ZWJ emoji and combining sequences
  "👨‍👩‍👧‍👦",
  "👩‍💻 пишет\n\n🏳️‍🌈 флаг\n👩🏽‍🚀",
  "е\u0301 й\u0306 \u200d\u200c",
];

for (const s of ROUND_TRIP_CASES) {
  test(`exact round-trip: ${JSON.stringify(s)}`, () => {
    const o = openText(s);
    assert.ok(["plain", "rich"].includes(o.mode));
    assert.strictEqual(writeText(o, o.doc), s);
  });
}

const FIXTURES = JSON.parse(readFileSync(new URL("./fixtures/markdown_cases.json", import.meta.url), "utf8"));

for (const c of FIXTURES) {
  test(`fixture: ${c.name}`, () => {
    const o = openText(c.markdown);
    if (c.name === "paren delimiter") {
      assert.ok(["plain", "rich"].includes(o.mode));
    } else {
      assert.strictEqual(o.mode, c.roundtrip);
    }
    assert.strictEqual(writeText(o, o.doc), c.markdown);
  });
}

test("unsupported block literals are distinguished", () => {
  const h = openText("# Heading");
  const f = openText("```\nкод\n```");
  assert.strictEqual(h.mode, "plain");
  assert.strictEqual(f.mode, "plain");
  assert.strictEqual(visibleText(h.doc), "# Heading");
  assert.strictEqual(visibleText(f.doc), "```\nкод\n```");
});

test("unpaired literal punctuation remains in rich mode", () => {
  const o = openText("цена ** без пары");
  assert.strictEqual(o.mode, "rich");
  assert.ok(visibleText(o.doc).includes("**"));
});

test("richSchema exposes approved nodes and marks", () => {
  assert.deepStrictEqual(
    Object.keys(richSchema.nodes).sort(),
    ["blockquote", "bullet_list", "doc", "hard_break", "heading", "list_item", "ordered_list", "paragraph", "text"]
  );
  assert.deepStrictEqual(Object.keys(richSchema.marks).sort(), ["em", "link", "strike", "strong"]);
});

test("rich visibleText is recursive and wordCount ignores markdown", () => {
  const o = openText("## Заголовок\n\n- один **два**\n- [три](https://example.kz)\n\n> цитата");
  assert.strictEqual(o.mode, "rich");
  const v = visibleText(o.doc);
  for (const w of ["Заголовок", "один", "два", "три", "цитата"]) assert.ok(v.includes(w));
  assert.ok(!v.includes("**") && !v.includes("https://") && !v.includes("## "));
  assert.strictEqual(wordCount(o.doc), 5);
});

test("empty rich document can start formatting in a blank doc", () => {
  const d = richSchema.node("doc", null, [richSchema.node("paragraph")]);
  assert.strictEqual(visibleText(d), "");
  assert.strictEqual(wordCount(d), 0);
});

test("300 seeded random strings round-trip exactly", () => {
  const alphabet = Array.from("*_#->1.[]() \n\tаӘ🙂");
  let seed = 123456789;
  const rnd = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  for (let i = 0; i < 300; i++) {
    const len = Math.floor(rnd() * 24);
    let s = "";
    for (let j = 0; j < len; j++) s += alphabet[Math.floor(rnd() * alphabet.length)];
    const o = openText(s);
    assert.strictEqual(writeText(o, o.doc), s, JSON.stringify(s));
  }
});

test("plainSchema has plain nodes and no marks", () => {
  for (const name of ["doc", "paragraph", "text", "hard_break"]) {
    assert.ok(plainSchema.nodes[name], `node ${name} is missing`);
  }
  assert.strictEqual(Object.keys(plainSchema.nodes).length, 4);
  assert.strictEqual(Object.keys(plainSchema.marks).length, 0);
});

test("openText splits leading and trailing whitespace outside the document", () => {
  const o = openText("\r\n\tтекст\r\n\t");
  assert.strictEqual(o.mode, "plain");
  assert.strictEqual(o.doc.type.schema, plainSchema);
  assert.strictEqual(o.lead, "\r\n\t");
  assert.strictEqual(o.trail, "\r\n\t");
  assert.strictEqual(visibleText(o.doc), "текст");
});

test("all-whitespace string goes entirely into lead", () => {
  const s = "\t\r\n \n\n\t";
  const o = openText(s);
  assert.strictEqual(o.lead, s);
  assert.strictEqual(o.trail, "");
  assert.strictEqual(visibleText(o.doc), "");
  assert.strictEqual(wordCount(o.doc), 0);
  assert.strictEqual(writeText(o, o.doc), s);
});

test("empty string opens as rich with empty lead/trail", () => {
  const o = openText("");
  assert.strictEqual(o.mode, "rich");
  assert.strictEqual(o.doc.type.schema, richSchema);
  assert.strictEqual(o.lead, "");
  assert.strictEqual(o.trail, "");
  assert.strictEqual(visibleText(o.doc), "");
  assert.strictEqual(wordCount(o.doc), 0);
});

test("writeText re-attaches lead and trail around an edited document", () => {
  const o = openText("\r\n\tстарое\r\n\t");
  const edited = plainSchema.node("doc", null, [
    plainSchema.node("paragraph", null, [plainSchema.text("новое")]),
  ]);
  assert.strictEqual(writeText(o, edited), "\r\n\tновое\r\n\t");
});

test("supported Markdown renders without delimiters", () => {
  const s = "**не жирный** и *звёздочки*";
  const o = openText(s);
  assert.strictEqual(o.mode, "rich");
  assert.strictEqual(visibleText(o.doc), "не жирный и звёздочки");
  assert.strictEqual(writeText(o, o.doc), s);
});

test("visibleText joins paragraphs with blank line and breaks with newline", () => {
  assert.strictEqual(visibleText(openText("a\n\nb").doc), "a\n\nb");
  assert.strictEqual(visibleText(openText("a\nb").doc), "a\nb");
  assert.strictEqual(visibleText(openText("a\n\n\nb").doc), "a\n\n\nb");
});

test("ZWJ emoji sequences are preserved intact", () => {
  const s = "👨‍👩‍👧 и 👩🏽‍🚀";
  const o = openText(s);
  assert.strictEqual(visibleText(o.doc), s);
  assert.strictEqual(writeText(o, o.doc), s);
});

test("wordCount counts visible words", () => {
  assert.strictEqual(wordCount(openText("Ёжик — Қазақстан\n\nдва").doc), 4);
  assert.strictEqual(wordCount(openText("").doc), 0);
  assert.strictEqual(wordCount(openText("   \n\n  ").doc), 0);
  assert.strictEqual(wordCount(openText("\r\n\tодин  два\r\n\r\nтри\t").doc), 3);
  assert.strictEqual(wordCount(openText("a\n\n\n\nb").doc), 2);
});

test("long interior whitespace round-trips exactly and quickly", () => {
  const s = "a" + " ".repeat(30000) + "b";
  const start = performance.now();
  const o = openText(s);
  const elapsed = performance.now() - start;
  assert.strictEqual(writeText(o, o.doc), s);
  assert.ok(elapsed < 100, `openText took ${elapsed}ms`);
});

test("unsupported syntax keeps surrounding Markdown literal", () => {
  for (const literal of [
    "# Заголовок",
    "~~~\nкод\n~~~",
    "`код`",
    "![картинка](https://example.kz/a.png)",
    "<b>тег</b>",
    "[локальная ссылка](/path)",
    "[письмо](mailto:user@example.kz)",
  ]) {
    const s = "**жирный**\n\n" + literal;
    const o = openText(s);
    assert.strictEqual(o.mode, "plain", literal);
    assert.strictEqual(visibleText(o.doc), s, literal);
    assert.strictEqual(writeText(o, o.doc), s, literal);
  }
});

test("rich serializer escapes edited text when raw text would introduce marks", () => {
  const opened = openText("");
  const edited = richSchema.node("doc", null, [
    richSchema.node("paragraph", null, richSchema.text("**буквально**")),
  ]);
  const serialized = writeText(opened, edited);
  assert.strictEqual(serialized, "\\*\\*буквально\\*\\*");
  assert.ok(openText(serialized).doc.content.eq(edited.content));
});

test("rich ordered lists preserve numbering across digit widths and indent breaks", () => {
  const s = "9. один\n   продолжение\n10. два\n    продолжение";
  const opened = openText(s);
  assert.strictEqual(opened.mode, "rich");
  assert.strictEqual(visibleText(opened.doc), "один\nпродолжение\n\nдва\nпродолжение");
  assert.strictEqual(writeText(opened, opened.doc), s);
});

test("document mode overrides the opening mode and keeps boundary whitespace", () => {
  const text = richSchema.text("текст", [richSchema.marks.strong.create()]);
  const paragraph = richSchema.node("paragraph", null, text);
  const attrs = { prefix: "\t", suffix: "\n" };
  const source = { lead: " ", trail: " ", mode: "rich" };
  const plain = richSchema.node("doc", { ...attrs, mode: "plain" }, paragraph);
  const rich = richSchema.node("doc", { ...attrs, mode: "rich" }, paragraph);
  assert.strictEqual(writeText(source, plain), "\tтекст\n");
  assert.strictEqual(writeText({ ...source, mode: "plain" }, rich), "\t**текст**\n");
});

test("link DOM rules accept only absolute HTTP(S) URLs", () => {
  const { parseDOM, toDOM } = richSchema.marks.link.spec;
  for (const href of ["javascript:alert(1)", "//example.kz", "https:", "/path", "mailto:user@example.kz"]) {
    assert.strictEqual(parseDOM[0].getAttrs({ getAttribute: () => href }), false, href);
    assert.deepStrictEqual(toDOM(richSchema.marks.link.create({ href })), ["span", 0], href);
  }
  const href = "https://example.kz/";
  assert.deepStrictEqual(parseDOM[0].getAttrs({ getAttribute: () => href }), { href });
  const [tag, attrs, content] = toDOM(richSchema.marks.link.create({ href }));
  assert.strictEqual(tag, "a");
  assert.strictEqual(attrs.href, href);
  assert.strictEqual(content, 0);
});

test("tables and indented code keep formatting markers literal", () => {
  for (const [source, visible] of [
    ["**жирный**\n\n| A | **B** |\n| --- | --- |\n| X | ~~Y~~ |", "**жирный**\n\n| A | **B** |\n| --- | --- |\n| X | ~~Y~~ |"],
    ["    **а**", "**а**"],
    ["**жирный**\n\n    ~~код~~", "**жирный**\n\n    ~~код~~"],
  ]) {
    const opened = openText(source);
    assert.strictEqual(opened.mode, "plain", source);
    assert.strictEqual(visibleText(opened.doc), visible, source);
    assert.strictEqual(writeText(opened, opened.doc), source);
  }
});

test("edited headings and paragraphs keep literal closing hashes and HTML alongside marks", () => {
  const doc = richSchema.node("doc", null, [
    richSchema.node("heading", { level: 2 }, richSchema.text("тема #")),
    richSchema.node("paragraph", null, [
      richSchema.text("жирный", [richSchema.marks.strong.create()]),
      richSchema.text(" <b>тег</b>"),
    ]),
  ]);
  const source = writeText({ mode: "rich" }, doc);
  const opened = openText(source);
  assert.strictEqual(opened.mode, "rich", source);
  assert.ok(opened.doc.content.eq(doc.content), source);
  assert.strictEqual(visibleText(opened.doc), "тема #\n\nжирный <b>тег</b>");
  assert.strictEqual(writeText(opened, opened.doc), source);
});

test("headings accept marked text and reject hard breaks", () => {
  const { heading, hard_break } = richSchema.nodes;
  const marked = richSchema.text("тема", [richSchema.marks.em.create()]);
  assert.doesNotThrow(() => heading.createChecked({ level: 2 }, marked));
  assert.throws(() => heading.createChecked({ level: 2 }, [marked, hard_break.create()]), RangeError);
});

test("edited blank blocks retain their type and preserve surrounding whitespace", () => {
  const paragraph = richSchema.node("paragraph");
  const item = richSchema.node("list_item", null, paragraph);
  const cases = [
    richSchema.node("heading", { level: 2 }),
    richSchema.node("heading", { level: 3 }),
    richSchema.node("bullet_list", null, item),
    richSchema.node("bullet_list", { tight: false }, [item, item]),
    richSchema.node("ordered_list", { order: 4 }, item),
    richSchema.node("blockquote", null, paragraph),
  ];
  for (const block of cases) {
    const doc = richSchema.node("doc", null, block);
    const source = writeText({ mode: "rich", lead: "\n", trail: "\t\n" }, doc);
    const opened = openText(source);
    assert.strictEqual(opened.mode, "rich", source);
    assert.strictEqual(opened.lead, "\n");
    assert.strictEqual(opened.trail, "\t\n");
    assert.strictEqual(opened.doc.firstChild.type, block.type);
    assert.strictEqual(opened.doc.firstChild.attrs.level, block.attrs.level);
    assert.strictEqual(opened.doc.firstChild.attrs.order, block.attrs.order);
    assert.ok(opened.doc.firstChild.content.eq(block.content));
    assert.strictEqual(visibleText(opened.doc), visibleText(doc));
    assert.strictEqual(writeText(opened, opened.doc), source);
  }
});

test("multi-paragraph list items save as a loose list and reopen with all item content", () => {
  const paragraph = (value) => richSchema.node("paragraph", null, richSchema.text(value));
  const items = [
    richSchema.node("list_item", null, [paragraph("a"), paragraph("b")]),
    richSchema.node("list_item", null, paragraph("c")),
  ];
  const doc = richSchema.node("doc", null, richSchema.node("ordered_list", { order: 4 }, items));
  const source = writeText({ mode: "rich" }, doc);
  assert.strictEqual(source, "4. a\n\n   b\n\n5. c");
  const opened = openText(source);
  assert.strictEqual(opened.mode, "rich");
  const list = opened.doc.firstChild;
  assert.strictEqual(list.attrs.order, 4);
  assert.ok(list.content.eq(doc.firstChild.content));
  assert.strictEqual(writeText(opened, opened.doc), source);
});

test("pasted HTTP links keep entity text and normalized URL characters on reopen", () => {
  const spec = richSchema.marks.link.spec.parseDOM[0];
  for (const [href, normalized] of [
    ["https://example.kz/a&copy;", "https://example.kz/a&copy;"],
    ['https://example.kz/a"b c', "https://example.kz/a%22b%20c"],
  ]) {
    const attrs = spec.getAttrs({ getAttribute: () => href });
    assert.deepStrictEqual(attrs, { href: normalized });
    const link = richSchema.marks.link.create(attrs);
    const doc = richSchema.node("doc", null,
      richSchema.node("paragraph", null, richSchema.text("сайт", [link])));
    const source = writeText({ mode: "rich" }, doc);
    const opened = openText(source);
    assert.strictEqual(opened.mode, "rich", source);
    assert.ok(opened.doc.content.eq(doc.content), source);
    assert.strictEqual(writeText(opened, opened.doc), source);
  }
});

test("escaped link labels preserve a literal separator in the URL query", () => {
  const source = "[a \\] b](https://example.kz/?a=1&b=2)";
  const opened = openText(source);
  assert.strictEqual(opened.mode, "rich");
  assert.strictEqual(writeText(opened, opened.doc), source);
});

test("a literal table edited beside formatted text reopens as rich text", () => {
  const { paragraph, hard_break } = richSchema.nodes;
  const bold = richSchema.text("жирный", [richSchema.marks.strong.create()]);
  const doc = richSchema.node("doc", null, [
    paragraph.create(null, bold),
    paragraph.create(null, [
      richSchema.text("| a | b |"),
      hard_break.create(),
      richSchema.text("| --- | --- |"),
      hard_break.create(),
      richSchema.text("| c | d |"),
    ]),
  ]);
  const source = writeText({ mode: "rich" }, doc);
  const opened = openText(source);
  assert.strictEqual(opened.mode, "rich", source);
  assert.ok(opened.doc.content.eq(doc.content), source);
  assert.strictEqual(writeText(opened, opened.doc), source);

  const ordinary = openText("a | b");
  assert.strictEqual(ordinary.mode, "rich");
  assert.strictEqual(writeText(ordinary, ordinary.doc), "a | b");
});

for (const source of ["[a \\] b](https://example.kz/) | c", "\\# heading | c"]) {
  test(`literal pipe stays rich when other punctuation is escaped: ${source}`, () => {
    const opened = openText(source);
    assert.strictEqual(opened.mode, "rich");
    assert.strictEqual(writeText(opened, opened.doc), source);
  });
}
