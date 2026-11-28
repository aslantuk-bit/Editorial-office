import test from "node:test";
import assert from "node:assert/strict";

import { diffDocs, tokenize } from "../static/editor/diff.js";
import { openText, plainSchema, richSchema } from "../static/editor/markdown.js";

const { nodes, marks } = richSchema;

function paragraphDoc(...lines) {
  return nodes.doc.create(null, lines.map((line) =>
    nodes.paragraph.create(null, line ? richSchema.text(line) : null)
  ));
}

function applyHunks(doc, other, ranges, side, otherSide) {
  // Apply right to left so unprocessed positions stay in the original coordinates.
  for (const hunk of ranges.toReversed()) {
    const from = hunk[side + "From"];
    const to = hunk[side + "To"];
    doc = doc.replace(from, to, other.slice(hunk[otherSide + "From"], hunk[otherSide + "To"]));
    doc.check();
  }
  return doc;
}

function assertReversible(base, current, ranges) {
  let baseEnd = 0;
  let curEnd = 0;
  for (const { baseFrom, baseTo, curFrom, curTo } of ranges) {
    assert.ok(baseFrom >= baseEnd && baseTo >= baseFrom && baseTo <= base.content.size);
    assert.ok(curFrom >= curEnd && curTo >= curFrom && curTo <= current.content.size);
    assert.ok(baseFrom < baseTo || curFrom < curTo);
    // A reviewer can choose any single hunk before deciding on the others.
    base.replace(baseFrom, baseTo, current.slice(curFrom, curTo)).check();
    current.replace(curFrom, curTo, base.slice(baseFrom, baseTo)).check();
    baseEnd = baseTo;
    curEnd = curTo;
  }
  assert.ok(applyHunks(base, current, ranges, "base", "cur").eq(current));
  assert.ok(applyHunks(current, base, ranges, "cur", "base").eq(base));
}

test("identical documents have no changes", () => {
  assert.deepEqual(diffDocs(paragraphDoc("тот же текст"), paragraphDoc("тот же текст")), []);
  assert.deepEqual(diffDocs(paragraphDoc(""), paragraphDoc("")), []);
});

test("a replaced word produces one hunk with both word ranges", () => {
  const base = paragraphDoc("а старый текст");
  const current = paragraphDoc("а новый текст");
  const ranges = diffDocs(base, current);
  assert.deepEqual(ranges, [{ baseFrom: 3, baseTo: 9, curFrom: 3, curTo: 8 }]);
  assertReversible(base, current, ranges);
});

test("insertions and deletions use empty ranges on the other side", () => {
  const base = paragraphDoc("текст здесь");
  const current = paragraphDoc("текст стоит здесь");
  const insertion = diffDocs(base, current);
  assert.equal(insertion.length, 1);
  assert.equal(insertion[0].baseFrom, insertion[0].baseTo);
  assert.ok(insertion[0].curFrom < insertion[0].curTo);
  assertReversible(base, current, insertion);

  const deletion = diffDocs(current, base);
  assert.equal(deletion.length, 1);
  assert.equal(deletion[0].curFrom, deletion[0].curTo);
  assert.ok(deletion[0].baseFrom < deletion[0].baseTo);
  assertReversible(current, base, deletion);
});

test("whitespace runs, punctuation and words are separate tokens", () => {
  const doc = paragraphDoc("Привет, \t мир!");
  const tokens = tokenize(doc);
  const textSpans = tokens.filter(({ from, to }) => from > 0 && to < doc.content.size);
  assert.deepEqual(textSpans.map(({ from, to }) => doc.textBetween(from, to)), [
    "Привет", ",", " \t ", "мир", "!",
  ]);
  assert.equal(tokens[0].from, 0);
  assert.equal(tokens.at(-1).to, doc.content.size);
  tokens.forEach(({ from, to }, index) => {
    assert.ok(to > from);
    if (index > 0) assert.equal(tokens[index - 1].to, from);
  });
});

test("adding bold marks changes only the marked word", () => {
  const base = openText("текст без правок").doc;
  const current = openText("текст **без** правок").doc;
  const ranges = diffDocs(base, current);
  assert.deepEqual(ranges, [{ baseFrom: 7, baseTo: 10, curFrom: 7, curTo: 10 }]);
  assertReversible(base, current, ranges);
});

test("changes to a link URL keep a visible change for the link text", () => {
  const base = openText("до [ссылка](https://example.com/old) после").doc;
  const current = openText("до [ссылка](https://example.com/new) после").doc;
  const ranges = diffDocs(base, current);
  assert.deepEqual(ranges, [{ baseFrom: 4, baseTo: 10, curFrom: 4, curTo: 10 }]);
  assertReversible(base, current, ranges);
});

test("changing a word beside an emoji keeps the emoji out of the hunk", () => {
  const base = paragraphDoc("👨‍👩‍👧 a");
  const current = paragraphDoc("👨‍👩‍👧 b");
  const ranges = diffDocs(base, current);
  assert.deepEqual(ranges, [{ baseFrom: 10, baseTo: 11, curFrom: 10, curTo: 11 }]);
  assertReversible(base, current, ranges);
});

test("a grapheme stays whole across text nodes with different marks", () => {
  const grapheme = "👩🏽‍🚀";
  const base = paragraphDoc(grapheme + " ёж");
  const current = nodes.doc.create(null, nodes.paragraph.create(null, [
    richSchema.text("👩", [marks.strong.create()]),
    richSchema.text("🏽‍🚀 ёж"),
  ]));
  const end = 1 + grapheme.length;
  for (const doc of [base, current]) {
    assert.deepEqual(tokenize(doc).filter(({ from, to }) => from < end && to > 1)
      .map(({ from, to }) => [from, to]), [[1, end]]);
  }
  const ranges = diffDocs(base, current);
  assert.deepEqual(ranges, [{ baseFrom: 1, baseTo: end, curFrom: 1, curTo: end }]);
  assertReversible(base, current, ranges);
});

test("a word boundary inside a Unicode grapheme cannot become a token boundary", () => {
  // U+0600 has Grapheme_Cluster_Break=Prepend. ICU word segmentation
  // can split it from the pictograph even though they form one grapheme.
  const base = paragraphDoc("\u0600👩 ёж");
  const current = paragraphDoc("\u0600🚀 ёж");
  const ranges = diffDocs(base, current);
  assert.deepEqual(ranges, [{ baseFrom: 1, baseTo: 4, curFrom: 1, curTo: 4 }]);
  assertReversible(base, current, ranges);
});

test("splitting a paragraph replaces one whitespace span with block boundaries", () => {
  const base = paragraphDoc("один два");
  const current = paragraphDoc("один", "два");
  const ranges = diffDocs(base, current);
  assert.deepEqual(ranges, [{ baseFrom: 5, baseTo: 6, curFrom: 5, curTo: 7 }]);
  assertReversible(base, current, ranges);
});

test("a heading level change produces a complete replaceable block", () => {
  const base = openText("## Заголовок\n\nтекст").doc;
  const current = openText("### Заголовок\n\nтекст").doc;
  const ranges = diffDocs(base, current);
  assert.deepEqual(ranges, [{ baseFrom: 0, baseTo: 11, curFrom: 0, curTo: 11 }]);
  assertReversible(base, current, ranges);
});

test("an ordered list start change produces a complete replaceable list", () => {
  const base = openText("2. первый\n3. второй\n\nтекст").doc;
  const current = openText("7. первый\n8. второй\n\nтекст").doc;
  const ranges = diffDocs(base, current);
  assert.equal(ranges.length, 1);
  assert.equal(ranges[0].baseFrom, 0);
  assert.equal(ranges[0].baseTo, base.firstChild.nodeSize);
  assertReversible(base, current, ranges);
});

test("list spacing changes are reversible while document metadata is ignored", () => {
  const base = openText("- первый\n- второй").doc;
  const loose = nodes.bullet_list.create({ tight: false }, base.firstChild.content);
  const current = nodes.doc.create(base.attrs, loose);
  assert.ok(diffDocs(base, current).length);
  assertReversible(base, current, diffDocs(base, current));
  const metadata = nodes.doc.create({mode:"plain",prefix:" ",suffix:" "},base.content);
  assert.deepEqual(diffDocs(base, metadata), []);

  const plain = plainSchema.nodes.doc.create(null, plainSchema.nodes.paragraph.create(null, plainSchema.text("текст")));
  assert.deepEqual(diffDocs(plain, paragraphDoc("текст")), []);
});

test("nested block changes can be accepted or rejected directly", () => {
  const base = openText("> - один\n>   - два\n> - три\n\nфинал").doc;
  const current = openText("> - один\n> - три\n\nфинал").doc;
  assert.equal(base.firstChild.type.name, "blockquote");
  assert.equal(current.firstChild.type.name, "blockquote");
  const ranges = diffDocs(base, current);
  assert.equal(ranges.length, 1);
  assertReversible(base, current, ranges);
});

test("inserting text into an empty document preserves the blank paragraph boundary", () => {
  const base = paragraphDoc("");
  const current = paragraphDoc("новый текст");
  const ranges = diffDocs(base, current);
  assert.deepEqual(ranges, [{ baseFrom: 1, baseTo: 1, curFrom: 1, curTo: 12 }]);
  assertReversible(base, current, ranges);
});

test("hunks reconstruct both versions across 300 pairs of seeded document variations", () => {
  let seed = 123456789;
  const pick = (limit) => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return Math.floor(seed / 2 ** 32 * limit);
  };
  const words = ["один", "два", "три", "👩🏽‍🚀", "Қазақстан", "test"];
  const sampleText = () => Array.from({ length: pick(5) }, () => words[pick(words.length)]).join(" ");
  const textNode = () => {
    const text = sampleText();
    return text ? richSchema.text(text) : null;
  };
  function block(depth) {
    switch (pick(depth > 0 ? 5 : 3)) {
      case 0: return nodes.paragraph.create();
      case 1: return nodes.paragraph.create(null, textNode());
      case 2: return nodes.heading.create({ level: 2 + pick(2) }, textNode());
      case 3: return nodes.blockquote.create(null, blocks(depth - 1));
      case 4: {
        const items = Array.from({ length: 1 + pick(3) }, () => nodes.list_item.create(null, [
          nodes.paragraph.create(null, textNode()),
          ...blocks(depth - 1),
        ]));
        return nodes.ordered_list.create({ order: 1 + pick(3) }, items);
      }
    }
  }
  function blocks(depth) {
    return Array.from({ length: 1 + pick(3) }, () => block(depth));
  }

  for (let trial = 0; trial < 300; trial++) {
    const shared = blocks(2);
    const base = nodes.doc.create(null, [...blocks(2), ...shared, ...blocks(2)]);
    const current = nodes.doc.create(null, [...blocks(2), ...shared, ...blocks(2)]);
    try {
      assertReversible(base, current, diffDocs(base, current));
    } catch (error) {
      throw new Error(`Trial ${trial}: ${base} → ${current}`, { cause: error });
    }
  }
});

test("ten scattered edits in 40,000 characters take under 30 ms at the median", (t) => {
  const words = Array.from({ length: 4444 }, (_, i) => "слово" + i.toString(36).padStart(3, "0"));
  const base = paragraphDoc(words.join(" ") + " край");
  assert.equal(base.textContent.length, 40_000);
  const samples = Array.from({ length: 5 }, (_, trial) => {
    const edited = words.slice();
    for (let i = 1; i <= 10; i++) edited[400 * i] = "замена" + trial + i;
    return paragraphDoc(edited.join(" ") + " край");
  });
  const durations = samples.map((current) => {
    const start = performance.now();
    const ranges = diffDocs(base, current);
    const duration = performance.now() - start;
    assert.equal(ranges.length, 10);
    assertReversible(base, current, ranges);
    return duration;
  });
  const median = durations.sort((a, b) => a - b)[2];
  t.diagnostic(`Median of five 40,000-character comparisons: ${median.toFixed(2)} ms`);
  assert.ok(median < 30, `median was ${median.toFixed(2)} ms`);
});

test("an extensive rewrite yields one reversible change with stable edges", () => {
  const oldWords = "старый-текст ".repeat(3_000).trimEnd();
  const newWords = "новый+фрагмент ".repeat(3_000).trimEnd();
  const base = paragraphDoc("начало " + oldWords + " конец");
  const current = paragraphDoc("начало " + newWords + " конец");
  const start = performance.now();
  const ranges = diffDocs(base, current);
  const duration = performance.now() - start;
  assert.deepEqual(ranges, [{
    baseFrom: 8, baseTo: 8 + oldWords.length, curFrom: 8, curTo: 8 + newWords.length,
  }]);
  assertReversible(base, current, ranges);
  assert.ok(duration < 250, `rewrite took ${duration.toFixed(2)} ms`);
});
