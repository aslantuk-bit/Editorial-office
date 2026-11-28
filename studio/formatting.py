"""Small, offline Markdown subset shared by publication adapters.

HTML is generated from parsed nodes; source HTML is always literal text.
"""
import html
import re
import string
import unicodedata
from urllib.parse import urlsplit

_PUNCT = frozenset(string.punctuation)

def _unescape(text):
    return re.sub(r'\\([!"#$%&\'()*+,\-./:;<=>?@\[\]\\^_`{|}~])', r'\1', text)


def _pairs(text):
    """Pair brackets once, rather than rescanning every malformed link."""
    brackets = []; parentheses = []; result = {}; i = 0
    while i < len(text):
        c = text[i]
        if c == '\\' and i + 1 < len(text) and text[i + 1] in _PUNCT:
            i += 2; continue
        if c == '[': brackets.append(i)
        elif c == '(': parentheses.append(i)
        elif c == ']' and brackets: result[brackets.pop()] = i
        elif c == ')' and parentheses: result[parentheses.pop()] = i
        i += 1
    return result


def _safe_url(value):
    if not re.match(r'^https?://', value, re.I) or re.search(r'[\s\x00-\x1f\x7f]', value):
        return False
    try:
        p = urlsplit(value)
        return p.scheme.lower() in ('http', 'https') and bool(p.hostname)
    except ValueError:
        return False


def _inline(text, depth=0):
    if depth >= 40:
        return [('text', text)]
    pairs = _pairs(text)
    frames = [[None, '', []]]
    def add(value):
        if value:
            nodes = frames[-1][2]
            if nodes and nodes[-1][0] == 'text' and isinstance(nodes[-1][1], list):
                nodes[-1][1].append(value)
            else:
                nodes.append(('text', [value]))
    i = 0
    while i < len(text):
        c = text[i]
        if c == '\\' and i + 1 < len(text) and text[i + 1] in _PUNCT:
            add(text[i + 1]); i += 2; continue
        if c == '`':
            end = i + 1
            while end < len(text) and text[end] == '`': end += 1
            close = text.find(text[i:end], end)
            if close >= 0:
                close += end - i; add(text[i:close]); i = close; continue
            add(text[i:]); break
        image = c == '!' and i + 1 < len(text) and text[i + 1] == '['
        start = i + 1 if image else i
        if image or c == '[':
            end_label = pairs.get(start)
            if end_label is not None and text[end_label + 1:end_label + 2] == '(':
                end_url = pairs.get(end_label + 1)
                if end_url is not None:
                    href = _unescape(text[end_label + 2:end_url])
                    if not image and _safe_url(href):
                        label = _inline(text[start + 1:end_label], depth + 1)
                        frames[-1][2].append(('link', label, href))
                    else:
                        add(text[i:end_url + 1])
                    i = end_url + 1; continue
        if c == '*' or text[i:i + 2] == '~~':
            end = i + 1
            while end < len(text) and text[end] == c: end += 1
            remaining = end - i
            if c == '~' and remaining < 2:
                add(c); i += 1; continue
            before = text[i - 1] if i else ' '
            after = text[end] if end < len(text) else ' '
            before_punct = before in _PUNCT or unicodedata.category(before)[0] in 'PS'
            after_punct = after in _PUNCT or unicodedata.category(after)[0] in 'PS'
            can_open = not after.isspace() and (not after_punct or before.isspace() or before_punct)
            can_close = not before.isspace() and (not before_punct or after.isspace() or after_punct)
            while remaining and can_close and len(frames) > 1:
                tag, marker, children = frames[-1]
                if marker[0] != c or len(marker) > remaining: break
                frames.pop(); frames[-1][2].append((tag, children)); remaining -= len(marker)
            if remaining and can_open:
                while remaining:
                    size = 2 if remaining >= 2 else 1
                    if c == '~' and size == 1: add('~'); break
                    marker = c * size
                    if len(frames) >= 40:
                        add(marker)
                    else:
                        frames.append(('s' if c == '~' else 'b' if size == 2 else 'i', marker, []))
                    remaining -= size
            elif remaining:
                add(c * remaining)
            i = end; continue
        add(c); i += 1
    while len(frames) > 1:
        _, marker, children = frames.pop()
        frames[-1][2].append(('text', marker)); frames[-1][2].extend(children)
    return frames[0][2]


def _render(nodes, telegram):
    out = []
    for node in nodes:
        kind, value = node[:2]
        if kind == 'text':
            if isinstance(value, list): value = ''.join(value)
            out.append(html.escape(value, quote=False) if telegram else value)
        elif kind == 'link':
            label = _render(value, telegram)
            href = node[2]
            if telegram:
                out.append('<a href="' + html.escape(href, quote=True) + '">' + label + '</a>')
            else:
                out.append(label if label == href else label + ' (' + href + ')')
        else:
            body = _render(value, telegram)
            out.append('<' + kind + '>' + body + '</' + kind + '>' if telegram else body)
    return ''.join(out)


def _convert(text, telegram, quoted=False, depth=0):
    if not isinstance(text, str):
        raise TypeError('Текст должен быть строкой')
    if depth >= 40: return html.escape(text, quote=False) if telegram else text
    lines = text.splitlines(keepends=True)
    table_lines = set()
    for index in range(1, len(lines)):
        cells = lines[index].strip().strip('|').split('|')
        if len(cells) < 2 or '|' not in lines[index - 1]: continue
        if not all(re.fullmatch(r'\s*:?-{3,}:?\s*', cell) for cell in cells): continue
        table_lines.update((index - 1, index))
        following = index + 1
        while following < len(lines) and '|' in lines[following] and lines[following].strip():
            table_lines.add(following); following += 1
    out = []; pending = []; quote = []; fence = None; in_list = False
    def flush():
        if pending:
            out.append(_render(_inline(''.join(pending)), telegram)); pending.clear()
    def flush_quote():
        if quote:
            tail = ''
            if quote[-1].endswith('\r\n'): tail = '\r\n'
            elif quote[-1].endswith('\n'): tail = '\n'
            joined = ''.join(quote)
            if tail: joined = joined[:-len(tail)]
            body = _convert(joined, telegram, True, depth + 1)
            out.append(('<blockquote>' + body + '</blockquote>' if telegram and not quoted else body) + tail)
            quote.clear()
    consumed = set()
    for index, line in enumerate(lines):
        if index in consumed: continue
        body = line.rstrip('\r\n'); end = line[len(body):]
        stripped = body.lstrip()
        if fence:
            flush(); flush_quote(); out.append(html.escape(line, quote=False) if telegram else line)
            if stripped.startswith(fence): fence = None
            continue
        found = re.match(r'^(`{3,}|~{3,})', stripped)
        if found:
            flush(); flush_quote(); fence = found[1]
            out.append(html.escape(line, quote=False) if telegram else line); continue
        list_match = re.match(r'^( *)(- |\d+\. )(.*)$', body)
        if (index in table_lines or re.match(r'^#{1} |^#{4,6} ', body)
            or (re.match(r'^(?: {4}|\t)', body) and not (in_list and list_match))
            or re.match(r'^\s*<[/!a-zA-Z]', body)):
            flush(); flush_quote(); out.append(html.escape(line, quote=False) if telegram else line); continue
        if body.startswith('>') and (len(body) == 1 or body[1] == ' '):
            flush(); quote.append(body[2:] if body.startswith('> ') else body[1:]); quote[-1] += end; continue
        flush_quote()
        if not body:
            flush(); out.append(end); continue
        heading = re.match(r'^#{2,3} (.*)$', body)
        if heading or list_match:
            flush()
            content = heading[1] if heading else list_match[3]
            if list_match:
                indent = len(list_match[1]) + len(list_match[2])
                following = index + 1
                while following < len(lines):
                    continuation = lines[following]
                    if not continuation.startswith(' ' * indent) or re.match(r'^ *(- |\d+\. )', continuation): break
                    content += end + continuation[indent:].rstrip('\r\n')
                    end = continuation[len(continuation.rstrip('\r\n')):]
                    consumed.add(following); following += 1
            rendered = _render(_inline(content), telegram)
            if heading and telegram: rendered = '<b>' + rendered + '</b>'
            if list_match:
                rendered = re.sub(r'(?<=\n)', ' ' * indent, rendered)
                rendered = list_match[1] + ('• ' if list_match[2] == '- ' else list_match[2]) + rendered
            in_list = bool(list_match)
            out.append(rendered + end)
        else:
            if body and not body.startswith(' '): in_list = False
            pending.append(line)
    flush(); flush_quote()
    return ''.join(out)


def markdown_to_plain(text):
    return _convert(text, False)


def markdown_to_telegram_html(text):
    return _convert(text, True)


def visible_length(text):
    return len(markdown_to_plain(text))


def telegram_visible_length(text):
    return len(html.unescape(re.sub(r'<[^>]*>', '', markdown_to_telegram_html(text))))
