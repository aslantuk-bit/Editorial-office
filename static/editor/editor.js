import {
  EditorState, EditorView, history, undo, redo, undoDepth, redoDepth, closeHistory, keymap, baseKeymap,
  DOMParser, Fragment, Slice, toggleMark, setBlockType, wrapIn, wrapInList, splitListItem, liftListItem, sinkListItem
} from '../vendor/editor-kit.js';
import { richSchema, openText, writeText, normalizeLinkHref, isRichRepresentable, visibleText, wordCount as countWords } from './markdown.js';
import {reviewPlugin, reviewKey, editorDoc, compareReview, reviewDecorations, strictReplace} from './review.js';
import { EMOJI_GROUPS, recentEmoji, pushRecent } from './emoji.js';

const LANGS = ['ru', 'kk', 'en'];
const FIELD = { ru: 'body', kk: 'kk_body', en: 'en_body' };
const cache = new Map();
const buttons = {};
const clipboardParser = DOMParser.fromSchema(richSchema);
let quiet = false, view = null, wrap = null, blockSelect = null, plainNote = null;
let hooks = {}, readOnly = false, entry = null, curLang = 'ru';
let emojiPicker = null, reviewCounter = null, reviewActions = null;

function mkDoc(opened, base = null) { return editorDoc(opened, base); }

function canFormat(state) { return !readOnly && state.doc.attrs.mode === 'rich'; }

function hardBreak(state, dispatch) {
  if (readOnly) return false;
  if (dispatch) {
    const { heading, paragraph, hard_break } = state.schema.nodes;
    const tr = state.tr.deleteSelection();
    if (tr.selection.$from.parent.type === heading) {
      tr.split(tr.selection.from, 1, [{ type: paragraph }]);
    } else {
      tr.replaceSelectionWith(hard_break.create());
    }
    dispatch(tr.scrollIntoView());
  }
  return true;
}

function markCommand(name) {
  return (state, dispatch) => toggleMark(state.schema.marks[name])(state, dispatch);
}

function formattingShortcut(command) {
  return (state, dispatch) => !canFormat(state) || command(state, dispatch);
}

function plugins() {
  return [
    history({ depth: 1000, newGroupDelay: 500 }),
    reviewPlugin(() => { updateToolbar(); hooks.onReviewUpdate?.(); }),
    keymap({
      'Mod-z': cmdUndo,
      'Shift-Mod-z': cmdRedo,
      'Mod-y': cmdRedo,
      'Mod-b': formattingShortcut(markCommand('strong')),
      'Mod-i': formattingShortcut(markCommand('em')),
      'Mod-k': formattingShortcut(editLink),
      'Enter': (state, dispatch) => canFormat(state) && splitListItem(state.schema.nodes.list_item)(state, dispatch),
      'Tab': (state, dispatch) => canFormat(state) && sinkListItem(state.schema.nodes.list_item)(state, dispatch),
      'Shift-Tab': (state, dispatch) => canFormat(state) && liftListItem(state.schema.nodes.list_item)(state, dispatch),
      'Shift-Enter': hardBreak
    }),
    keymap(baseKeymap)
  ];
}

function mkState(opened, base = null, empty = false) { const doc=mkDoc(opened,base); return EditorState.create({ schema: richSchema, doc: doc.type.create({...doc.attrs,reviewEmpty:empty},doc.content), plugins: plugins() }); }

function cmdUndo(state, dispatch) { return !readOnly && undo(state, dispatch); }
function cmdRedo(state, dispatch) { return !readOnly && redo(state, dispatch); }

function enclosingList(selection, nodes) {
  const { $from, $to } = selection;
  for (let depth = $from.depth - 1; depth > 0; depth--) {
    const node = $from.node(depth);
    if (depth <= $to.depth && $from.start(depth) === $to.start(depth) &&
        (node.type === nodes.bullet_list || node.type === nodes.ordered_list)) return { node, depth };
  }
  return null;
}

function toggleList(name) {
  return (state, dispatch) => {
    const { nodes } = state.schema;
    const type = nodes[name];
    const list = enclosingList(state.selection, nodes);
    if (!list) return wrapInList(type)(state, dispatch);
    if (list.node.type === type) return liftListItem(nodes.list_item)(state, dispatch);
    if (dispatch) {
      const pos = state.selection.$from.before(list.depth);
      dispatch(state.tr.setNodeMarkup(pos, type, { tight: list.node.attrs.tight }).scrollIntoView());
    }
    return true;
  };
}

function quoteRange(state) {
  const { $from, $to } = state.selection;
  return $from.blockRange($to, (node) => node.type === state.schema.nodes.blockquote);
}

function toggleQuote(state, dispatch) {
  const range = quoteRange(state);
  if (!range) return wrapIn(state.schema.nodes.blockquote)(state, dispatch);
  if (dispatch) dispatch(state.tr.lift(range, range.depth - 1).scrollIntoView());
  return true;
}

function changeBlock(state, dispatch, value) {
  const { paragraph, heading, hard_break } = state.schema.nodes;
  if (value === 'paragraph') return setBlockType(paragraph)(state, dispatch);
  const attrs = { level: Number(value) };
  const { from, to } = state.selection;
  const breaks = [];
  state.doc.nodesBetween(from, to, (node, pos, parent, index) => {
    if (!node.isTextblock) return;
    if (node.type === paragraph && parent.canReplaceWith(index, index + 1, heading)) {
      node.forEach((child, offset) => {
        if (child.type === hard_break) breaks.push(pos + 1 + offset);
      });
    }
    return false;
  });
  if (!breaks.length) return setBlockType(heading, attrs)(state, dispatch);

  // Heading nodes cannot contain hard breaks, so split at each former break.
  const tr = state.tr.setBlockType(from, to, heading, attrs);
  for (const at of breaks.reverse()) {
    tr.split(tr.mapping.map(at), 1, [{ type: paragraph }]);
  }
  dispatch(tr.scrollIntoView());
  return true;
}

function linkAtSelection(state) {
  const { from, to, empty, $from } = state.selection;
  const type = state.schema.marks.link;
  if (!empty) {
    let mark;
    state.doc.nodesBetween(from, to, (node) => { mark ||= type.isInSet(node.marks); });
    return { from, to, mark };
  }
  const ranges = [];
  $from.parent.forEach((node, offset) => {
    const mark = type.isInSet(node.marks);
    if (!mark) return;
    const start = $from.start() + offset;
    const end = start + node.nodeSize;
    const previous = ranges.at(-1);
    if (previous?.to === start && previous.mark.eq(mark)) previous.to = end;
    else ranges.push({ from: start, to: end, mark });
  });
  return ranges.find((range) => range.from <= from && from <= range.to) || { from, to };
}

function editLink(state) {
  if (typeof window.modal !== 'function') return false;
  if (!state.selection.$from.parent.type.allowsMarkType(state.schema.marks.link)) return false;
  const { from, to, mark } = linkAtSelection(state);
  const { doc, selection } = state;
  const material = entry;
  const lang = curLang;
  const isCurrent = () => entry === material && curLang === lang;
  window.modal('Ссылка',
    '<label for="word-link-url">URL</label><input id="word-link-url" name="url" inputmode="url" autocomplete="off" placeholder="https://…" autofocus>',
    (form) => {
      const current = view.state;
      if (!isCurrent() || current.doc !== doc || !canFormat(current)) {
        throw new Error('Текст изменился. Откройте ссылку заново.');
      }
      const value = String(form.get('url') || '').trim();
      const href = normalizeLinkHref(value);
      if (value && !href) throw new Error('Укажите ссылку с http:// или https://.');
      const type = current.schema.marks.link;
      const tr = current.tr.setSelection(selection);
      if (!href) tr.removeMark(from, to, type);
      else if (from === to) tr.replaceSelectionWith(current.schema.text(href, [type.create({ href })]), false);
      else tr.addMark(from, to, type.create({ href }));
      if (tr.docChanged) view.dispatch(tr.scrollIntoView());
    }, 'Применить');
  const input = document.getElementById('word-link-url');
  input.value = mark?.attrs.href || '';
  input.select();
  input.closest('dialog').addEventListener('close', () => {
    if (isCurrent() && !readOnly && !view.hasFocus()) view.focus();
  }, { once: true });
  return true;
}

function activeMark(state, name) {
  const { from, to, empty, $from } = state.selection;
  const type = state.schema.marks[name];
  return empty ? Boolean(type.isInSet(state.storedMarks || $from.marks())) : state.doc.rangeHasMark(from, to, type);
}

function updateToolbar() {
  if (!view) return;
  const state = view.state;
  updateReviewToolbar();
  const disabled = !canFormat(state);
  const list = disabled ? null : enclosingList(state.selection, state.schema.nodes);
  buttons.undo.disabled = readOnly || undoDepth(state) === 0;
  buttons.redo.disabled = readOnly || redoDepth(state) === 0;
  buttons.emoji.disabled = readOnly || !entry;
  if (emojiPicker && !emojiPicker.isCurrent()) emojiPicker.close();
  for (const name of ['strong', 'em', 'strike', 'bullet_list', 'ordered_list', 'blockquote', 'link']) {
    buttons[name].disabled = disabled;
  }
  for (const name of ['strong', 'em', 'strike']) {
    buttons[name].setAttribute('aria-pressed', !disabled && activeMark(state, name));
  }
  for (const name of ['bullet_list', 'ordered_list']) {
    buttons[name].setAttribute('aria-pressed', list?.node.type.name === name);
  }
  buttons.blockquote.setAttribute('aria-pressed', !disabled && Boolean(quoteRange(state)));
  const block = state.selection.$from.parent;
  blockSelect.value = block.type === state.schema.nodes.heading ? String(block.attrs.level) : 'paragraph';
  blockSelect.disabled = disabled;
  plainNote.hidden = state.doc.attrs.mode !== 'plain';
}

function curState(lang) { return entry && lang !== curLang ? entry.states[lang] : view.state; }

function applyTo(lang, tr) {
  if (lang === curLang) { view.dispatch(tr); return; }
  entry.states[lang] = entry.states[lang].apply(tr);
  if (tr.docChanged && hooks.onChange && !quiet) hooks.onChange();
}

function addButton(group, name, symbol, label, action, shortcut) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = symbol;
  button.setAttribute('aria-label', label);
  button.title = label;
  if (shortcut) button.setAttribute('aria-keyshortcuts', shortcut);
  button.addEventListener('mousedown', (event) => event.preventDefault());
  button.addEventListener('click', () => {
    if (button.disabled) return;
    const dialogOpened = action(view.state, (tr) => view.dispatch(tr));
    if (name !== 'link' || !dialogOpened) view.focus();
  });
  buttons[name] = button;
  group.appendChild(button);
}

function addEmojiGroup(popup, name, items, choose) {
  const section = document.createElement('section');
  const heading = document.createElement('h3');
  heading.id = 'word-emoji-group-' + popup.children.length;
  heading.textContent = name;
  section.setAttribute('role', 'group');
  section.setAttribute('aria-labelledby', heading.id);
  const grid = document.createElement('div');
  grid.className = 'word-emoji-grid';
  for (const emoji of items) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = emoji;
    button.addEventListener('click', () => choose(emoji));
    grid.appendChild(button);
  }
  section.append(heading, grid);
  popup.appendChild(section);
}

function addEmojiPicker(group) {
  const trigger = document.createElement('button');
  trigger.type = 'button';
  trigger.textContent = '🙂';
  trigger.title = 'Смайлы';
  trigger.setAttribute('aria-label', 'Смайлы');
  trigger.setAttribute('aria-haspopup', 'dialog');
  trigger.setAttribute('aria-expanded', 'false');
  trigger.addEventListener('mousedown', (event) => event.preventDefault());
  trigger.addEventListener('click', () => {
    if (trigger.disabled) return;
    if (emojiPicker) { emojiPicker.close(); return; }

    const { doc, selection, storedMarks } = view.state;
    const material = entry, lang = curLang;
    const popup = document.createElement('div');
    popup.className = 'word-emoji-picker';
    popup.id = 'word-emoji-picker';
    popup.tabIndex = -1;
    popup.setAttribute('role', 'dialog');
    popup.setAttribute('aria-label', 'Смайлы');

    const listeners = new AbortController();
    const options = { capture: true, signal: listeners.signal };
    const isCurrent = () => !readOnly && material === entry && lang === curLang && view.state.doc === doc;
    const close = () => {
      if (emojiPicker?.close !== close) return;
      emojiPicker = null;
      listeners.abort();
      popup.remove();
      trigger.setAttribute('aria-expanded', 'false');
      trigger.removeAttribute('aria-controls');
    };
    const choose = (emoji) => {
      if (emojiPicker?.close !== close || !isCurrent()) return;
      const tr = view.state.tr.setSelection(selection).setStoredMarks(storedMarks);
      close();
      view.dispatch(tr.insertText(emoji).scrollIntoView());
      pushRecent(emoji);
      view.focus();
    };
    const position = () => {
      const space = 8;
      const viewportWidth = document.documentElement.clientWidth;
      const viewportHeight = document.documentElement.clientHeight;
      const anchor = trigger.getBoundingClientRect();
      if (anchor.bottom <= 0 || anchor.top >= viewportHeight) { close(); return; }
      const width = popup.offsetWidth;
      const left = Math.max(space, Math.min(anchor.left, viewportWidth - width - space));
      const below = viewportHeight - anchor.bottom - 2 * space;
      const above = anchor.top - 2 * space;
      const openUp = below < Math.min(300, popup.scrollHeight) && above > below;
      const height = Math.min(360, Math.max(0, openUp ? above : below));
      popup.style.left = left + 'px';
      popup.style.maxHeight = height + 'px';
      popup.style.top = (openUp ? anchor.top - space - popup.offsetHeight : anchor.bottom + space) + 'px';
    };

    const recent = recentEmoji();
    addEmojiGroup(popup, 'Недавние', recent, choose);
    for (const { name, items } of EMOJI_GROUPS) addEmojiGroup(popup, name, items, choose);
    emojiPicker = { close, isCurrent };
    group.appendChild(popup);
    trigger.setAttribute('aria-expanded', 'true');
    trigger.setAttribute('aria-controls', popup.id);
    position();
    popup.focus({ preventScroll: true });

    document.addEventListener('click', (event) => {
      if (!popup.contains(event.target) && !trigger.contains(event.target)) close();
    }, options);
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      const restoreFocus = popup.contains(document.activeElement);
      close();
      if (restoreFocus) trigger.focus();
    }, options);
    window.addEventListener('resize', position, options);
    window.addEventListener('scroll', (event) => {
      if (event.target !== popup) position();
    }, options);
  });
  buttons.emoji = trigger;
  group.appendChild(trigger);
}

function toolbar() {
  const bar = document.createElement('div');
  bar.className = 'word-toolbar';
  bar.setAttribute('role', 'group');
  bar.setAttribute('aria-label', 'Форматирование текста');
  const group = () => {
    const node = document.createElement('div');
    node.className = 'word-toolbar-group';
    return bar.appendChild(node);
  };
  const historyGroup = group(), marks = group();
  addButton(historyGroup, 'undo', '↶', 'Отменить', cmdUndo);
  addButton(historyGroup, 'redo', '↷', 'Повторить', cmdRedo);
  addButton(marks, 'strong', 'Ж', 'Жирный', markCommand('strong'), 'Meta+B Control+B');
  addButton(marks, 'em', 'К', 'Курсив', markCommand('em'), 'Meta+I Control+I');
  addButton(marks, 'strike', 'З̶', 'Зачёркнутый', markCommand('strike'));

  blockSelect = document.createElement('select');
  blockSelect.setAttribute('aria-label', 'Стиль абзаца');
  for (const [value, label] of [['paragraph', 'Обычный текст'], ['2', 'Заголовок'], ['3', 'Подзаголовок']]) {
    blockSelect.add(new Option(label, value));
  }
  blockSelect.addEventListener('change', () => {
    if (canFormat(view.state)) changeBlock(view.state, (tr) => view.dispatch(tr), blockSelect.value);
    updateToolbar();
    view.focus();
  });
  group().appendChild(blockSelect);

  const lists = group(), insert = group();
  addButton(lists, 'bullet_list', '•', 'Маркированный список', toggleList('bullet_list'));
  addButton(lists, 'ordered_list', '1.', 'Нумерованный список', toggleList('ordered_list'));
  addButton(insert, 'blockquote', '❝', 'Цитата', toggleQuote);
  addButton(insert, 'link', '🔗', 'Ссылка', editLink, 'Meta+K Control+K');
  addEmojiPicker(insert);
  const review = group(); review.classList.add('word-review-toolbar');
  const action = (name, text, fn, label=text) => {
    const b=document.createElement('button'); b.type='button'; b.textContent=text;
    b.setAttribute('aria-label',label); b.addEventListener('mousedown',e=>e.preventDefault());
    b.onclick=()=>{if(!b.disabled)fn();}; review.appendChild(b); buttons[name]=b; return b;
  };
  action('reviewToggle','Правки',toggleReview);
  reviewCounter=document.createElement('span'); review.appendChild(reviewCounter);
  action('reviewPrev','‹',()=>navigateChange(-1),'Предыдущая правка');
  action('reviewNext','›',()=>navigateChange(1),'Следующая правка');
  action('reviewAcceptAll','Принять все',acceptAll);
  action('reviewRejectAll','Отклонить все',rejectAll);
  reviewActions=document.createElement('div'); reviewActions.className='word-review-actions';
  for(const [text,fn] of [['Принять правку',()=>decideChange(true)],['Отклонить правку',()=>decideChange(false)]]) {
    const b=document.createElement('button');b.type='button';b.textContent=text;b.onclick=fn;
    b.onmousedown=e=>e.preventDefault();reviewActions.appendChild(b);
  }
  bar.appendChild(reviewActions);
  return bar;
}

function normalizePastedHeadings(dom) {
  for (const heading of dom.querySelectorAll('h2, h3')) {
    const breaks = Array.from(heading.querySelectorAll('br'));
    if (!breaks.length) continue;
    const owner = heading.ownerDocument;
    const range = owner.createRange();
    range.selectNodeContents(heading);
    const first = heading.cloneNode(false);
    const blocks = [first];
    let block = first;
    for (const br of breaks) {
      range.setEndBefore(br);
      block.appendChild(range.cloneContents());
      range.setStartAfter(br);
      block = owner.createElement('p');
      blocks.push(block);
    }
    range.setEnd(heading, heading.childNodes.length);
    block.appendChild(range.cloneContents());
    heading.replaceWith(...blocks);
  }
}

function headingPasteSlice(state, slice) {
  const { heading, paragraph, hard_break } = state.schema.nodes;
  const first = slice.content.firstChild;
  if (!first || state.selection.$from.parent.type !== heading) return slice;

  let content, rest;
  if (first.isInline) {
    let size = 0;
    slice.content.forEach((node, offset) => {
      if (offset === size && node.isInline) size += node.nodeSize;
    });
    content = slice.content.cut(0, size);
    rest = slice.content.cut(size);
  } else if (slice.openStart && first.isTextblock) {
    content = first.content;
    rest = slice.content.cut(first.nodeSize);
  } else {
    return slice;
  }

  const lines = [[]];
  content.forEach((node) => {
    if (node.type === hard_break) lines.push([]);
    else lines.at(-1).push(node);
  });
  if (lines.length === 1) return slice;

  // Keep the first line open so it joins the existing heading. Each break starts a paragraph.
  const paragraphs = Fragment.fromArray(lines.map((line) => paragraph.create(null, line)));
  return new Slice(paragraphs.append(rest), 1, rest.size ? slice.openEnd : 1);
}

function insertPaste(editor, slice) {
  editor.dispatch(editor.state.tr.replaceSelection(slice).scrollIntoView().setMeta('uiEvent', 'paste'));
}

function pastePlain(editor, event, text) {
  event.preventDefault();
  if (!text || !editor.editable) return true;
  const { schema } = editor.state;
  const paragraphs = text.replace(/\r\n?/g, '\n').split('\n\n').map((part) => {
    const content = [];
    part.split('\n').forEach((line, index) => {
      if (index) content.push(schema.nodes.hard_break.create());
      if (line) content.push(schema.text(line));
    });
    return schema.nodes.paragraph.create(null, content);
  });
  const slice = Slice.maxOpen(Fragment.fromArray(paragraphs));
  insertPaste(editor, headingPasteSlice(editor.state, slice));
  return true;
}

function mount(container, h) {
  hooks = h || {};
  if (view) {
    if (wrap.parentNode !== container) emojiPicker?.close();
    container.appendChild(wrap);
    updateToolbar();
    return;
  }
  wrap = document.createElement('div');
  wrap.className = 'word-editor';
  plainNote = document.createElement('p');
  plainNote.className = 'word-plain-note';
  plainNote.textContent = 'Текст открыт без оформления, чтобы ничего не изменилось';
  const host = document.createElement('div');
  host.className = 'word-editor-surface';
  wrap.append(toolbar(), plainNote, host);
  container.appendChild(wrap);

  let plainPasteShortcut = false;
  const htmlFallback = new WeakSet();
  view = new EditorView(host, {
    state: mkState(openText('')),
    editable: () => !readOnly,
    transformPastedHTML(html) {
      const doc = new window.DOMParser().parseFromString(html, 'text/html');
      for (const node of doc.querySelectorAll('style, link, script, img, iframe, object, embed')) node.remove();
      for (const node of doc.querySelectorAll('[style]')) node.removeAttribute('style');
      return doc.body.innerHTML;
    },
    clipboardParser: {
      parseSlice(dom, options) {
        normalizePastedHeadings(dom);
        for (const cell of dom.querySelectorAll('table td, table th')) {
          const block = cell.ownerDocument.createElement('div');
          block.append(...cell.childNodes);
          cell.replaceWith(block);
        }
        return clipboardParser.parseSlice(dom, options);
      }
    },
    handleDOMEvents: {
      keydown(_view, event) {
        plainPasteShortcut = event.shiftKey && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'v';
        return false;
      },
      keyup() { plainPasteShortcut = false; return false; },
      blur() { plainPasteShortcut = false; return false; },
      paste(editor, event) {
        const plain = plainPasteShortcut || editor.state.doc.attrs.mode === 'plain';
        plainPasteShortcut = false;
        if (!plain) return false;
        const text = event.clipboardData?.getData('text/plain');
        if (!text && event.clipboardData?.getData('text/html')) {
          htmlFallback.add(event);
          return false;
        }
        return pastePlain(editor, event, text);
      }
    },
    handlePaste(editor, event, slice) {
      const { content } = slice;
      const { hard_break } = editor.state.schema.nodes;
      const leafText = (node) => node.type === hard_break ? '\n' : '';
      if (!content.textBetween(0, content.size, '', leafText)) return true;
      if (htmlFallback.has(event)) {
        return pastePlain(editor, event, content.textBetween(0, content.size, '\n\n', leafText));
      }
      const normalized = headingPasteSlice(editor.state, slice);
      if (normalized === slice) return false;
      insertPaste(editor, normalized);
      return true;
    },
    dispatchTransaction(tr) {
      let ns = view.state.apply(tr);
      if (!quiet && entry && tr.docChanged && ns.doc.attrs.mode === 'rich') {
        const message = 'Оформление этого выделения нельзя сохранить. Выделите слово или число целиком.';
        const notify = () => { if (typeof window.toast === 'function') window.toast(message, true); };
        const sameText = visibleText(ns.doc) === visibleText(view.state.doc);
        let nearbyMark = false;
        const pos = ns.selection.from;
        ns.doc.nodesBetween(Math.max(0, pos - 2), Math.min(ns.doc.content.size, pos + 2), (node) => {
          if (node.marks.length) nearbyMark = true;
        });
        for (const step of tr.steps) {
          step.slice?.content.descendants((node) => { if (node.marks.length) nearbyMark = true; });
        }
        if ((sameText || nearbyMark) && !isRichRepresentable(ns.doc)) {
          if (sameText) { notify(); updateToolbar(); return; }
          const compact = (text) => text.replace(/\s+/g, ' ').trim();
          const visibleMatches = () => compact(visibleText(openText(writeText(entry.opened[curLang], ns.doc)).doc)) === compact(visibleText(ns.doc));
          if (!visibleMatches()) {
            // Keep newly typed text; remove only marks that prevent its safe encoding.
            const spans = [];
            ns.doc.descendants((node, at) => {
              if (node.isText && node.marks.length) spans.push({ at, end: at + node.nodeSize, marks: node.marks });
            });
            spans.sort((a, b) => Math.abs(a.at - pos) - Math.abs(b.at - pos));
            for (const span of spans) {
              for (const mark of span.marks) tr.removeMark(span.at, span.end, mark);
              tr.setStoredMarks(null);
              ns = view.state.apply(tr);
              if (visibleMatches()) break;
            }
            notify();
          }
        }
      }
      view.updateState(ns);
      if (entry) entry.states[curLang] = ns;
      updateToolbar();
      if (tr.docChanged && hooks.onChange && !quiet) hooks.onChange();
    }
  });
  view.dom.id = 'body-input';
  view.dom.setAttribute('aria-label', 'Текст материала');
  view.dom.setAttribute('role', 'textbox');
  view.dom.setAttribute('aria-multiline', 'true');
  updateToolbar();
}

function textsOf(m) { return { body: m.body == null ? '' : String(m.body), kk_body: m.kk_body == null ? '' : String(m.kk_body), en_body: m.en_body == null ? '' : String(m.en_body) }; }

function open(material, lang) {
  emojiPicker?.close();
  const prevQuiet = quiet;
  quiet = true;
  try { openInner(material, lang); } finally { quiet = prevQuiet; }
}

function openInner(material, lang) {
  if (!view) return;
  const id = material.id;
  const fresh = textsOf(material);
  let e = cache.get(id);
  if (!e) {
    const opened = {}, states = {};
    LANGS.forEach((l) => { opened[l] = openText(fresh[FIELD[l]]); states[l] = mkState(opened[l],material.review_base?.[FIELD[l]]??null,l==='ru'&&material.review_base!=null&&!Object.keys(material.review_base).length); });
    e = { opened, states, serialized: {}, saved: fresh, savedBase: structuredClone(material.review_base??null), revision: material.revision };
    cache.set(id, e);
    entry = e; curLang = LANGS.indexOf(lang) >= 0 ? lang : 'ru';
    view.updateState(e.states[curLang]);
  } else {
    entry = e; curLang = LANGS.indexOf(lang) >= 0 ? lang : 'ru';
    view.updateState(e.states[curLang]);
    if (e.revision !== material.revision) {
      const cur = api.getTexts(), changed = {};
      Object.keys(fresh).forEach((k) => { if (fresh[k] !== cur[k]) changed[k] = fresh[k]; });
      api.applyExternal({...changed,review_base:material.review_base??null});
      e.saved = fresh; e.savedBase=structuredClone(material.review_base??null);
      e.revision = material.revision;
    }
  }
  updateToolbar();
}

function switchLanguage(lang) {
  if (!view || !entry || LANGS.indexOf(lang) < 0) return;
  emojiPicker?.close();
  flushReview();
  curLang = lang;
  view.updateState(entry.states[lang]);
  updateToolbar();
}

function readText(lang) {
  const { doc } = curState(lang);
  const previous = entry.serialized[lang];
  if (previous?.doc === doc) return previous.text;
  const text = writeText(entry.opened[lang], doc);
  entry.serialized[lang] = { doc, text };
  return text;
}

function getTexts() {
  const out = { body: '', kk_body: '', en_body: '' };
  if (!entry) return out;
  LANGS.forEach((l) => { out[FIELD[l]] = readText(l); });
  return out;
}

function baseEqual(a,b){return a===null||b===null?a===b:Object.keys(a).length===Object.keys(b).length&&Object.keys(a).every(k=>a[k]===b[k]);}

function isDirty() {
  if (!entry) return false;
  const t = getTexts(), s = entry.saved;
  return t.body !== s.body || t.kk_body !== s.kk_body || t.en_body !== s.en_body || !baseEqual(getReviewBase(),entry.savedBase);
}

function markSaved(material) {
  if (!entry) return;
  const cur = getTexts(), m = material || {};
  entry.saved = {
    body: m.body == null ? cur.body : String(m.body),
    kk_body: m.kk_body == null ? cur.kk_body : String(m.kk_body),
    en_body: m.en_body == null ? cur.en_body : String(m.en_body)
  };
  entry.savedBase=structuredClone(Object.hasOwn(m,'review_base')?m.review_base:getReviewBase());
  if (m.revision !== undefined) entry.revision = m.revision;
  applyTo(curLang, closeHistory(view.state.tr));
}

function applyExternal(texts) {
  if (!entry || !texts) return;
  const hasBase=Object.hasOwn(texts,'review_base');
  LANGS.forEach(l => {
    const f=FIELD[l], st=curState(l), oldText=readText(l);
    const text=texts[f]==null?oldText:String(texts[f]);
    const base=hasBase?(texts.review_base?.[f]??null):st.doc.attrs.reviewBase;
    const empty=l==='ru'&&hasBase?!!(texts.review_base&&!Object.keys(texts.review_base).length):st.doc.attrs.reviewEmpty;
    if(text===oldText&&base===st.doc.attrs.reviewBase&&empty===st.doc.attrs.reviewEmpty)return;
    const tr=closeHistory(st.tr);
    if(text!==oldText){
      const next=mkDoc(openText(text));tr.replaceWith(0,st.doc.content.size,next.content);
      for(const attr of ['prefix','suffix','mode'])tr.setDocAttribute(attr,next.attrs[attr]);
    }
    tr.setDocAttribute('reviewBase',base).setDocAttribute('reviewEmpty',empty);
    applyTo(l,tr);applyTo(l,closeHistory(curState(l).tr));
  });
  updateToolbar();
}

function getReviewBase() {
  if(!entry)return null;
  const out={};for(const l of LANGS){const raw=curState(l).doc.attrs.reviewBase;if(raw!==null)out[FIELD[l]]=raw;}
  return Object.keys(out).length?out:(curState('ru').doc.attrs.reviewEmpty?{}:null);
}
function setReviewBase(base){if(!readOnly)applyExternal({review_base:base});}
function reviewCounts(){const out={ru:0,kk:0,en:0};if(entry)for(const l of LANGS)out[l]=reviewKey.getState(curState(l)).hunks.length;return out;}
function flushReview(){if(view&&reviewKey.getState(view.state).dirty)view.dispatch(view.state.tr.setMeta(reviewKey,{refresh:true}));}
function updateReviewToolbar(){
  if(!reviewCounter||!entry)return;
  const state=view.state, r=reviewKey.getState(state),enabled=state.doc.attrs.reviewBase!==null;
  buttons.reviewToggle.disabled=readOnly;buttons.reviewToggle.setAttribute('aria-pressed',String(enabled));
  reviewCounter.textContent='Правок: '+r.hunks.length;
  for(const name of ['reviewPrev','reviewNext','reviewAcceptAll','reviewRejectAll'])buttons[name].disabled=readOnly||!r.hunks.length;
  reviewActions.hidden=readOnly||r.selected<0||!r.hunks[r.selected];
}
function activeBase(value){const base={...(getReviewBase()||{})};if(value===null)delete base[FIELD[curLang]];else base[FIELD[curLang]]=value;setReviewBase(Object.keys(base).length?base:null);}
function toggleReview(){
  if(readOnly||!entry)return;flushReview();
  if(view.state.doc.attrs.reviewBase===null){activeBase(readText(curLang));return;}
  const material=entry,lang=curLang,doc=view.state.doc;
  const turnOff=()=>{if(entry!==material||curLang!==lang||view.state.doc!==doc||readOnly)throw Error('Текст изменился. Повторите действие.');activeBase(null);};
  if(reviewKey.getState(view.state).hunks.length&&typeof window.modal==='function')
    window.modal('Выключить правки?','<p>Все правки в текущем языке будут приняты.</p>',turnOff,'Принять все и выключить');
  else turnOff();
}
function acceptAll(){if(readOnly||!entry)return;activeBase(readText(curLang));view.focus();}
function rejectAll(){
  if(readOnly||!entry)return;const raw=view.state.doc.attrs.reviewBase;if(raw===null)return;
  applyExternal({[FIELD[curLang]]:raw});view.focus();
}
function navigateChange(direction){
  if(readOnly||!entry)return;flushReview();const r=reviewKey.getState(view.state);if(!r.hunks.length)return;
  const i=r.selected<0?(direction>0?0:r.hunks.length-1):(r.selected+direction+r.hunks.length)%r.hunks.length;
  view.dispatch(view.state.tr.setMeta(reviewKey,{selected:i}));
  const at=Math.min(view.state.doc.content.size,r.hunks[i].curFrom);
  const node=view.domAtPos(at).node; (node.nodeType===1?node:node.parentElement)?.scrollIntoView({block:'nearest'});
}
function decideChange(accept){
  if(readOnly||!entry)return;flushReview();const st=view.state,r=reviewKey.getState(st),h=r.hunks[r.selected];if(!h)return;
  try{
    if(accept){
      const base=h.metadata?st.doc:r.base.replace(h.baseFrom,h.baseTo,st.doc.slice(h.curFrom,h.curTo));
      activeBase(writeText(openText(r.raw),base));
    }else if(h.metadata)applyExternal({[FIELD[curLang]]:r.raw});
    else {const tr=closeHistory(st.tr);strictReplace(tr,h.curFrom,h.curTo,r.base.slice(h.baseFrom,h.baseTo));view.dispatch(tr);view.dispatch(closeHistory(view.state.tr));}
    view.focus();
  }catch(e){window.toast?.(e.message,true);}
}

function compareView(container,baseText,currentText){
  const base=mkDoc(openText(baseText)),current=mkDoc(openText(currentText)),hunks=compareReview(base,current);
  const state=EditorState.create({schema:richSchema,doc:current});
  const compare=new EditorView(container,{state,editable:()=>false,decorations:()=>reviewDecorations(base,current,hunks),handleClick:()=>true});
  return {hunks,destroy:()=>compare.destroy()};
}
function restoreFragment(baseText,currentText,hunk){
  if(readOnly||!entry)throw Error('Редактор пока недоступен');
  if(readText(curLang)!==currentText)throw Error('Текст изменился. Откройте сравнение заново.');
  const st=view.state,base=mkDoc(openText(baseText));
  const before=readText(curLang),tr=closeHistory(st.tr);
  if(hunk.metadata){const next=base;tr.replaceWith(0,st.doc.content.size,next.content);for(const a of ['prefix','suffix','mode'])tr.setDocAttribute(a,next.attrs[a]);}
  else strictReplace(tr,hunk.curFrom,hunk.curTo,base.slice(hunk.baseFrom,hunk.baseTo));
  if(st.doc.attrs.reviewBase===null)tr.setDocAttribute('reviewBase',before);
  view.dispatch(tr);view.dispatch(closeHistory(view.state.tr));
}

function setReadOnly(on) {
  readOnly = !!on;
  if (view) view.setProps({ editable: () => !readOnly });
  updateToolbar();
}

function wordCount() { return view ? countWords(view.state.doc) : 0; }

const api = {
  mount, open, switchLanguage, getTexts, isDirty, markSaved, applyExternal, setReadOnly, wordCount,
  setReviewBase, getReviewBase, reviewCounts, acceptAll, rejectAll, nextChange:()=>navigateChange(1), prevChange:()=>navigateChange(-1), compareView, restoreFragment,
  undo() { return view ? cmdUndo(view.state, (tr) => view.dispatch(tr)) : false; },
  redo() { return view ? cmdRedo(view.state, (tr) => view.dispatch(tr)) : false; }
};

window.WordEditor = api;
window.dispatchEvent(new CustomEvent('word-editor-ready'));
