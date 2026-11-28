const wordSegmenter = new Intl.Segmenter("ru", { granularity: "word" });
const graphemeSegmenter = new Intl.Segmenter("ru", { granularity: "grapheme" });
const whitespace = /^\s+$/u;

// Keep a bounded Myers trace and cap work in long matching runs as well.
const maxDistance = 1_024;
const maxWork = 1_000_000;

function sortedAttrs(attrs) {
  return Object.keys(attrs).sort().map((name) => [name, attrs[name]]);
}

function markKey(node) {
  return node.marks.length
    ? JSON.stringify(node.marks.map((mark) => JSON.stringify([mark.type.name, sortedAttrs(mark.attrs)])).sort())
    : "";
}

function nodeKey(node) {
  const name = node.type.name;
  // Document metadata has no position tokens; block attributes affect formatting.
  const attrs = sortedAttrs(node.attrs);
  return JSON.stringify([name, attrs]);
}

function appendTextTokens(tokens, text, start, runs, context) {
  let runIndex = 0;

  function emit(from, to) {
    while (runs[runIndex].end <= from) runIndex++;
    const value = text.slice(from, to);
    const firstMark = runs[runIndex].key;
    let key = "text:" + value;
    if (runs[runIndex].end < to) {
      const changes = [firstMark];
      // Offsets preserve formatting that changes within a word or grapheme.
      while (runs[runIndex].end < to) {
        const offset = runs[runIndex++].end - from;
        changes.push(offset, runs[runIndex].key);
      }
      key = "marked:" + JSON.stringify([value, ...changes]);
    } else if (firstMark) {
      key = "marked:" + JSON.stringify([value, firstMark]);
    }
    tokens.push({ key, from: start + from, to: start + to, context });
  }

  const graphemes = graphemeSegmenter.segment(text)[Symbol.iterator]();
  let graphemeEnd = 0;
  let wordFrom = 0;
  let spaceFrom = -1;
  for (const { index, segment } of wordSegmenter.segment(text)) {
    const to = index + segment.length;
    while (graphemeEnd < to) {
      const part = graphemes.next().value;
      graphemeEnd = part.index + part.segment.length;
    }
    // Some word breaks (for example after a Unicode Prepend character)
    // fall inside a grapheme. Keep accumulating until both boundaries agree.
    if (graphemeEnd !== to) continue;

    const from = wordFrom;
    wordFrom = to;
    if (whitespace.test(from === index ? segment : text.slice(from, to))) {
      if (spaceFrom === -1) spaceFrom = from;
      continue;
    }
    if (spaceFrom !== -1) {
      emit(spaceFrom, from);
      spaceFrom = -1;
    }
    emit(from, to);
  }
  if (spaceFrom !== -1) emit(spaceFrom, text.length);
}

function collectTokens(doc, contexts) {
  const tokens = [];

  function visit(parent, start, context) {
    let text = "";
    let textStart = start;
    let runs = [];

    function flushText() {
      if (!text) return;
      appendTextTokens(tokens, text, textStart, runs, context);
      text = "";
      runs = [];
    }

    parent.forEach((node, offset) => {
      const from = start + offset;
      if (node.isText) {
        if (!text) textStart = from;
        text += node.text;
        const key = markKey(node);
        const last = runs.at(-1);
        if (last?.key === key) last.end = text.length;
        else runs.push({ end: text.length, key });
        return;
      }

      // Concatenate adjacent text nodes before segmenting, since a mark can
      // start or end within a grapheme. An inline atom ends the text run.
      flushText();
      const to = from + node.nodeSize;
      const key = nodeKey(node);
      if (node.isLeaf) {
        tokens.push({ key: "leaf:" + JSON.stringify([key, markKey(node)]), from, to, context });
        return;
      }

      // Open and close positions are separate boundary tokens, including for
      // an empty block. Internal matches need the same ancestor markup so a
      // heading, list or quote change brings along the content it encloses.
      const scope = context + ":" + key;
      if (!contexts.has(scope)) contexts.set(scope, contexts.size + 1);
      tokens.push({ key: "open:" + key, from, to: from + 1, context });
      visit(node, from + 1, contexts.get(scope));
      tokens.push({ key: "close:" + key, from: to - 1, to, context });
    });

    flushText();
  }

  visit(doc, 0, 0);
  return tokens;
}

export function tokenize(doc) {
  return collectTokens(doc, new Map()).map(({ key, from, to }) => ({ key, from, to }));
}

function sameToken(base, current) {
  return base.context === current.context && base.key === current.key;
}

function cameFromInsertion(depth, index, previous) {
  return index === 0 || (index < depth && previous[index - 1] < previous[index]);
}

function backtrack(trace, x, y) {
  const edits = [];
  for (let depth = trace.length - 1; depth > 0; depth--) {
    const diagonal = x - y;
    const index = (diagonal + depth) / 2;
    const previous = trace[depth - 1];
    const insertion = cameFromInsertion(depth, index, previous);
    const baseFrom = previous[insertion ? index : index - 1];
    const curFrom = baseFrom - (insertion ? diagonal + 1 : diagonal - 1);
    edits.push({
      baseFrom, baseTo: baseFrom + (insertion ? 0 : 1),
      curFrom, curTo: curFrom + (insertion ? 1 : 0),
    });
    x = baseFrom;
    y = curFrom;
  }
  return edits.reverse();
}

function shortestEdits(base, current, start, baseEnd, curEnd) {
  const baseLength = baseEnd - start;
  const curLength = curEnd - start;
  const limit = Math.min(baseLength + curLength, maxDistance);
  if (Math.abs(baseLength - curLength) > limit) return null;

  const trace = [];
  let previous = [0];
  let remaining = maxWork;
  for (let depth = 0; depth <= limit; depth++) {
    // At edit distance d, only d + 1 diagonals are reachable. Keep the
    // furthest base coordinate on each diagonal and save it for backtracking.
    const frontier = new Int32Array(depth + 1);
    trace.push(frontier);
    for (let index = 0; index <= depth; index++) {
      if (--remaining < 0) return null;
      const diagonal = 2 * index - depth;
      let x = cameFromInsertion(depth, index, previous) ? previous[index] : previous[index - 1] + 1;
      let y = x - diagonal;
      while (x < baseLength && y < curLength && sameToken(base[start + x], current[start + y])) {
        if (--remaining < 0) return null;
        x++;
        y++;
      }
      frontier[index] = x;
      if (x >= baseLength && y >= curLength) return backtrack(trace, baseLength, curLength);
    }
    previous = frontier;
  }
  return null;
}

function mergeEdits(edits, start) {
  const hunks = [];
  for (const edit of edits) {
    const baseFrom = start + edit.baseFrom;
    const curFrom = start + edit.curFrom;
    const baseTo = start + edit.baseTo;
    const curTo = start + edit.curTo;
    const previous = hunks.at(-1);
    if (previous?.baseTo === baseFrom && previous.curTo === curFrom) {
      previous.baseTo = baseTo;
      previous.curTo = curTo;
    } else {
      hunks.push({ baseFrom, baseTo, curFrom, curTo });
    }
  }
  return hunks;
}

export function diffDocs(base, current) {
  if (base.eq(current)) return [];

  const contexts = new Map();
  const baseTokens = collectTokens(base, contexts);
  const curTokens = collectTokens(current, contexts);
  let start = 0;
  let baseEnd = baseTokens.length;
  let curEnd = curTokens.length;
  while (start < baseEnd && start < curEnd && sameToken(baseTokens[start], curTokens[start])) {
    start++;
  }
  while (baseEnd > start && curEnd > start && sameToken(baseTokens[baseEnd - 1], curTokens[curEnd - 1])) {
    baseEnd--;
    curEnd--;
  }
  if (start === baseEnd && start === curEnd) return [];

  const fullSpan = { baseFrom: start, baseTo: baseEnd, curFrom: start, curTo: curEnd };
  const edits = start === baseEnd || start === curEnd
    ? null
    : shortestEdits(baseTokens, curTokens, start, baseEnd, curEnd);
  const hunks = edits ? mergeEdits(edits, start) : [fullSpan];

  // Every token occupies its exact ProseMirror interval. Insertion/deletion
  // endpoints map to the same cut on the side with no changed tokens.
  const basePos = (index) => baseTokens[index]?.from ?? base.content.size;
  const curPos = (index) => curTokens[index]?.from ?? current.content.size;
  return hunks.map(({ baseFrom, baseTo, curFrom, curTo }) => ({
    baseFrom: basePos(baseFrom), baseTo: basePos(baseTo),
    curFrom: curPos(curFrom), curTo: curPos(curTo),
  }));
}
