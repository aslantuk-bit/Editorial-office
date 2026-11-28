import { MarkdownIt, MarkdownParser, MarkdownSerializer, Schema } from "../vendor/editor-kit.js";

const documentAttrs = {
  prefix: { default: null },
  suffix: { default: null },
  mode: { default: null },
  reviewBase: { default: null },
  reviewEmpty: { default: false },
};

const commonNodes = {
  paragraph: {
    content: "inline*",
    group: "block",
    parseDOM: [{ tag: "p" }],
    toDOM: () => ["p", 0],
  },
  text: { group: "inline" },
  hard_break: {
    inline: true,
    group: "inline",
    selectable: false,
    parseDOM: [{ tag: "br" }],
    toDOM: () => ["br"],
  },
};

export const plainSchema = new Schema({
  nodes: { doc: { content: "paragraph+", attrs: documentAttrs }, ...commonNodes },
});

export function normalizeLinkHref(href) {
  if (typeof href !== "string") return null;
  const value = href.trim();
  if (!/^https?:\/\//i.test(value) || /[\x00-\x1f\x7f]/.test(value)) return null;
  try {
    return markdown.normalizeLink(new URL(value).href);
  } catch {
    return null;
  }
}

export const richSchema = new Schema({
  nodes: {
    doc: { content: "block+", attrs: documentAttrs },
    ...commonNodes,
    heading: {
      content: "text*",
      group: "block",
      defining: true,
      attrs: { level: { default: 2, validate: (level) => {
        if (level !== 2 && level !== 3) throw new RangeError("Unsupported heading level");
      } } },
      parseDOM: [2, 3].map((level) => ({ tag: "h" + level, attrs: { level } })),
      toDOM: (node) => [node.attrs.level === 3 ? "h3" : "h2", 0],
    },
    bullet_list: {
      content: "list_item+",
      group: "block",
      attrs: { tight: { default: true } },
      parseDOM: [{ tag: "ul" }],
      toDOM: () => ["ul", 0],
    },
    ordered_list: {
      content: "list_item+",
      group: "block",
      attrs: { order: { default: 1 }, tight: { default: true } },
      parseDOM: [{ tag: "ol", getAttrs: (dom) => {
        const start = dom.getAttribute("start");
        return { order: /^\d{1,9}$/.test(start) ? Number(start) : 1 };
      } }],
      toDOM: (node) => ["ol", node.attrs.order === 1 ? {} : { start: node.attrs.order }, 0],
    },
    list_item: {
      content: "paragraph block*",
      defining: true,
      parseDOM: [{ tag: "li" }],
      toDOM: () => ["li", 0],
    },
    blockquote: {
      content: "block+",
      group: "block",
      defining: true,
      parseDOM: [{ tag: "blockquote" }],
      toDOM: () => ["blockquote", 0],
    },
  },
  marks: {
    strong: {
      parseDOM: [{ tag: "strong" }, { tag: "b" }],
      toDOM: () => ["strong", 0],
    },
    em: {
      parseDOM: [{ tag: "em" }, { tag: "i" }],
      toDOM: () => ["em", 0],
    },
    strike: {
      parseDOM: [{ tag: "s" }, { tag: "strike" }, { tag: "del" }],
      toDOM: () => ["s", 0],
    },
    link: {
      attrs: { href: { validate: "string" } },
      inclusive: false,
      parseDOM: [{ tag: "a[href]", getAttrs: (dom) => {
        const href = normalizeLinkHref(dom.getAttribute("href"));
        return href ? { href } : false;
      } }],
      toDOM: (mark) => {
        const href = normalizeLinkHref(mark.attrs.href);
        return href ? ["a", { href }, 0] : ["span", 0];
      },
    },
  },
});

const supportedRules = [
  "heading", "list", "blockquote", "paragraph", "newline", "emphasis",
  "strikethrough", "link", "escape",
];
const markdown = new MarkdownIt("zero", {
  breaks: true,
  linkify: false,
  typographer: false,
  html: false,
}).enable(supportedRules);

const unsupported = Symbol("unsupported Markdown");
// Inspect other schemes as tokens so an unsafe link can keep the whole field literal.
markdown.validateLink = () => true;

function listIsTight(tokens, index) {
  const level = tokens[index].level;
  for (let i = index + 1; i < tokens.length && tokens[i].level > level; i++) {
    if (tokens[i].type === "paragraph_open" && tokens[i].level === level + 2) return tokens[i].hidden;
  }
  return true;
}

const parser = new MarkdownParser(richSchema, markdown, {
  paragraph: { block: "paragraph" },
  heading: { block: "heading", getAttrs: (token) => {
    const level = Number(token.tag.slice(1));
    if (level !== 2 && level !== 3) throw unsupported;
    return { level };
  } },
  bullet_list: { block: "bullet_list", getAttrs: (_, tokens, index) => ({
    tight: listIsTight(tokens, index),
  }) },
  ordered_list: { block: "ordered_list", getAttrs: (token, tokens, index) => ({
    order: Number(token.attrGet("start") ?? 1),
    tight: listIsTight(tokens, index),
  }) },
  list_item: { block: "list_item" },
  blockquote: { block: "blockquote" },
  softbreak: { node: "hard_break" },
  hardbreak: { node: "hard_break" },
  strong: { mark: "strong" },
  em: { mark: "em" },
  s: { mark: "strike" },
  link: { mark: "link", getAttrs: (token) => {
    const href = token.attrGet("href");
    if (!normalizeLinkHref(href)) throw unsupported;
    return { href };
  } },
});

// Recognize disabled syntax only to reject it. These tokens never enter the schema.
const syntaxCheck = new MarkdownIt("zero", { html: true }).enable([
  ...supportedRules, "fence", "backticks", "image", "html_block", "html_inline", "table", "code",
]);
syntaxCheck.validateLink = () => true;
const unsupportedTokens = new Set([
  "fence", "code_inline", "image", "html_block", "html_inline", "table_open", "code_block",
]);

function hasUnsupportedSyntax(text) {
  return syntaxCheck.parse(text, {}).some((token) =>
    unsupportedTokens.has(token.type) || token.children?.some((child) => unsupportedTokens.has(child.type))
  );
}

function parseRich(text) {
  try {
    return parser.parse(text);
  } catch (error) {
    if (error === unsupported) return null;
    throw error;
  }
}

function isList(node) {
  return node.type === richSchema.nodes.bullet_list || node.type === richSchema.nodes.ordered_list;
}

function renderList(state, node) {
  // Separate items with blank lines if the contents also need blank lines.
  let needsLoose = false;
  let hasContent = false;
  node.forEach((item) => {
    item.forEach((block, _, index) => {
      if (index > 0 && !isList(block)) needsLoose = true;
      if (index > 0 || block.childCount > 0) hasContent = true;
    });
  });
  const tight = !needsLoose && (node.attrs.tight || !hasContent);
  const list = tight === node.attrs.tight
    ? node
    : node.type.create({ ...node.attrs, tight }, node.content);
  // Each item supplies its own indentation so 9. and 10. can share a list.
  state.renderList(list, "", () => "");
}

function makeSerializer(escape, escapeExtraCharacters = /(?<!\\)(?:\\\\)*[<>]/g) {
  return new MarkdownSerializer({
    paragraph(state, node) {
      state.renderInline(node);
      state.closeBlock(node);
    },
    heading(state, node) {
      state.write("#".repeat(node.attrs.level) + " ");
      state.renderInline(node, false);
      state.closeBlock(node);
    },
    blockquote(state, node) {
      state.wrapBlock("> ", null, node, () => state.renderContent(node));
    },
    bullet_list: renderList,
    ordered_list: renderList,
    list_item(state, node, list, index) {
      const marker = list.type.name === "ordered_list" ? (list.attrs.order + index) + ". " : "- ";
      state.wrapBlock(" ".repeat(marker.length), marker, node, () => state.renderContent(node));
    },
    hard_break(state) {
      state.write("\n");
    },
    text(state, node, parent, index) {
      if (index && parent.child(index - 1).type.name === "hard_break") state.atBlockStart = true;
      if (escape && parent.type === richSchema.nodes.heading) {
        state.text(state.esc(node.text).replace(/#/g, "\\$&"), false);
      } else {
        state.text(node.text, escape);
      }
    },
  }, {
    strong: { open: "**", close: "**", mixable: true, expelEnclosingWhitespace: true },
    em: { open: "*", close: "*", mixable: true, expelEnclosingWhitespace: true },
    strike: { open: "~~", close: "~~", mixable: true, expelEnclosingWhitespace: true },
    link: {
      open: (_, mark) => normalizeLinkHref(mark.attrs.href) ? "[" : "",
      close: (_, mark) => {
        const { href } = mark.attrs;
        if (!normalizeLinkHref(href)) return "";
        const destination = escape ? href.replace(/[\\()"]|&(?=[#a-z][a-z0-9]*;)/gi, "\\$&") : href;
        return "](" + destination + ")";
      },
    },
  }, {
    // A leading > may already be escaped. Match only after an even number of backslashes.
    escapeExtraCharacters,
  });
}

const minimalSerializer = makeSerializer(false);
const escapedSerializer = makeSerializer(true);
const escapedTableSerializer = makeSerializer(true, /(?<!\\)(?:\\\\)*[<>|]/g);

function sameRichContent(left, right) {
  if (left.eq(right)) return true;
  if (left.childCount !== right.childCount) return false;
  for (let i = 0; i < left.childCount; i++) {
    const a = left.child(i);
    const b = right.child(i);
    // List tightness controls blank lines and can change with editing.
    if (isList(a)) {
      if (a.type !== b.type || a.attrs.order !== b.attrs.order) return false;
    } else if (!a.sameMarkup(b) || a.text !== b.text) {
      return false;
    }
    if (!sameRichContent(a.content, b.content)) return false;
  }
  return true;
}

function serializeRich(doc) {
  const candidate = minimalSerializer.serialize(doc);
  const parsed = hasUnsupportedSyntax(candidate) ? null : parseRich(candidate);
  if (parsed && sameRichContent(parsed.content, doc.content)) return candidate;
  const escaped = escapedSerializer.serialize(doc);
  if (escaped.includes("|") && syntaxCheck.parse(escaped, {}).some((token) => token.type === "table_open")) {
    return escapedTableSerializer.serialize(doc);
  }
  return escaped;
}

export function isRichRepresentable(doc) {
  const text = serializeRich(doc);
  const parsed = hasUnsupportedSyntax(text) ? null : parseRich(text);
  if (!parsed) return false;
  // Word clipboard HTML may add empty layout paragraphs. They must not cause
  // otherwise safe marks to be removed from the surrounding text.
  const signature = (node) => {
    const children = [];
    node.forEach((child) => {
      if (node.childCount > 1 && child.type.name === 'paragraph' && child.content.size === 0) return;
      children.push(signature(child));
    });
    const attrs = node.type.name === 'doc' ? {} : isList(node) ? { order: node.attrs.order } : node.attrs;
    return [node.type.name, attrs, node.text || '', node.marks.map((mark) => [mark.type.name, mark.attrs]), children];
  };
  return JSON.stringify(signature(parsed)) === JSON.stringify(signature(doc));
}

function buildPlainDoc(core) {
  const paragraphs = core.split("\n\n").map((para) => {
    const content = [];
    para.split("\n").forEach((part, i) => {
      if (i > 0) content.push(plainSchema.nodes.hard_break.create());
      if (part !== "") content.push(plainSchema.text(part));
    });
    return plainSchema.nodes.paragraph.create(null, content);
  });
  return plainSchema.nodes.doc.create(null, paragraphs);
}

export function openText(text) {
  const s = String(text == null ? "" : text);
  const lead = /^\s*/.exec(s)[0];
  const rest = s.slice(lead.length);
  const core = rest.trimEnd();
  const trail = rest.slice(core.length);
  // Recognize indented code before moving the original whitespace outside the document.
  if (!s.includes("\r") && !hasUnsupportedSyntax(s)) {
    const rich = parseRich(rest);
    if (rich) {
      const serialized = serializeRich(rich);
      if (serialized === core) return { mode: "rich", doc: rich, lead, trail };
      // Keep the marker's space in an empty heading, list item or quotation.
      if (serialized === core + " " && trail.startsWith(" ")) {
        return { mode: "rich", doc: rich, lead, trail: trail.slice(1) };
      }
      // Markdown-it can keep trailing Unicode whitespace as part of inline text.
      if (trail) {
        const trimmed = parseRich(core);
        if (trimmed && serializeRich(trimmed) === core) return { mode: "rich", doc: trimmed, lead, trail };
      }
    }
  }
  return { mode: "plain", doc: buildPlainDoc(core), lead, trail };
}

export function visibleText(doc) {
  const blocks = [];
  doc.descendants((node) => {
    if (!node.isTextblock) return;
    let text = "";
    node.forEach((child) => {
      text += child.type.name === "hard_break" ? "\n" : child.text || "";
    });
    blocks.push(text);
    return false;
  });
  return blocks.join("\n\n");
}

export function writeText(opened, doc) {
  const { prefix, suffix, mode } = doc.attrs;
  const pre = prefix ?? opened.lead ?? "";
  const suf = suffix ?? opened.trail ?? "";
  const content = (mode ?? opened.mode) === "rich" ? serializeRich(doc) : visibleText(doc);
  return pre + content + suf;
}

export function wordCount(doc) {
  const t = visibleText(doc).trim();
  return t === "" ? 0 : t.split(/\s+/).length;
}
