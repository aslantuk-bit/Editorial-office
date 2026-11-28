import { Decoration, DecorationSet, Plugin, PluginKey } from '../vendor/editor-kit.js';
import { openText, richSchema, writeText } from './markdown.js';
import { diffDocs } from './diff.js';

export const reviewKey = new PluginKey('word-review');

export function editorDoc(opened, reviewBase = null) {
  const { doc, mode, lead: prefix, trail: suffix } = opened;
  const content = mode === 'rich' ? doc.content : richSchema.nodeFromJSON(doc.toJSON()).content;
  return richSchema.nodes.doc.create({ prefix, suffix, mode, reviewBase }, content);
}

export function compareReview(base, current) {
  const hunks = diffDocs(base, current);
  if (!hunks.length && writeText({}, base) !== writeText({}, current)) {
    const edges = base.attrs.prefix !== current.attrs.prefix || base.attrs.suffix !== current.attrs.suffix;
    hunks.push({ baseFrom: 0, baseTo: 0, curFrom: 0, curTo: 0, metadata: true,
      label: edges ? 'Пробелы в начале или конце текста' : 'Изменение оформления текста' });
  }
  return hunks;
}

function widget(at, index, className, label) {
  return Decoration.widget(at, () => {
    const node = document.createElement('span');
    node.dataset.rvIndex = String(index);
    node.className = className;
    node.contentEditable = 'false';
    node.textContent = label;
    return node;
  }, { side: -1, ignoreSelection: true });
}

export function reviewDecorations(base, current, hunks) {
  const decorations = [];
  hunks.forEach(({ baseFrom, baseTo, curFrom, curTo, metadata, label }, index) => {
    if (metadata) {
      decorations.push(widget(curFrom, index, 'rv-structure', label));
      return;
    }
    if (baseFrom < baseTo) {
      const removed = base.textBetween(baseFrom, baseTo, '\n', '\n');
      decorations.push(widget(curFrom, index, 'rv-del', removed.trim() ? removed : removed ? 'Пробел или перенос' : 'Граница абзаца'));
    }
    if (curFrom < curTo) {
      decorations.push(Decoration.inline(curFrom, curTo, {class: 'rv-ins', 'data-rv-index': String(index)}));
      if (!current.textBetween(curFrom, curTo, '', '')) {
        decorations.push(widget(curFrom, index, 'rv-ins rv-structure', 'Новая граница или перенос'));
      }
    }
  });
  return DecorationSet.create(current, decorations);
}

// Node.replace enforces equal open depths and schema compatibility before Transform can fit a slice.
export function strictReplace(tr, from, to, slice) {
  const expected = tr.doc.replace(from, to, slice);
  tr.replace(from, to, slice);
  if (!tr.doc.eq(expected)) throw new Error('Не удалось точно восстановить фрагмент.');
  return tr;
}

function compute(doc, previous) {
  const raw = doc.attrs.reviewBase;
  const base = raw == null ? null : previous?.raw === raw ? previous.base : editorDoc(openText(raw));
  const hunks = base ? compareReview(base, doc) : [];
  return { base, raw, hunks, dirty: false, selected: -1,
    decorations: base ? reviewDecorations(base, doc, hunks) : DecorationSet.empty };
}

export function reviewPlugin(onUpdate = () => {}) {
  return new Plugin({
    key: reviewKey,
    state: {
      init: (_, state) => compute(state.doc),
      apply(tr, previous) {
        const meta = tr.getMeta(reviewKey);
        if (previous.raw !== tr.doc.attrs.reviewBase || meta?.refresh) return compute(tr.doc, previous);
        if (tr.docChanged && previous.base) return { ...previous, dirty: true, selected: -1,
          decorations: previous.decorations.map(tr.mapping, tr.doc) };
        if (meta?.selected !== undefined) return { ...previous, selected: meta.selected };
        return previous;
      }
    },
    view(view) {
      let timer;
      return {
        update(view) {
          clearTimeout(timer);
          if (reviewKey.getState(view.state).dirty) timer = setTimeout(() => {
            view.dispatch(view.state.tr.setMeta(reviewKey, {refresh:true}));
            onUpdate();
          }, 150);
        },
        destroy() { clearTimeout(timer); }
      };
    },
    props: {
      decorations: state => reviewKey.getState(state).decorations,
      handleClick(view, pos, event) {
        const target = event.target.closest?.('[data-rv-index]');
        if (!target || !view.editable) return false;
        const result = reviewKey.getState(view.state);
        // A stale decoration may refer to a different hunk after recomputation.
        if (result.dirty) view.dispatch(view.state.tr.setMeta(reviewKey, {refresh: true}));
        const fresh = reviewKey.getState(view.state);
        const index = result.dirty ? fresh.hunks.findIndex(h => h.curFrom <= pos && pos <= h.curTo)
          : Number(target.dataset.rvIndex);
        if (index >= 0 && fresh.hunks[index]) view.dispatch(view.state.tr.setMeta(reviewKey, {selected:index}));
        return true;
      }
    }
  });
}
