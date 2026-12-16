"""Обложка поста: заголовок крупным шрифтом, 1080×1350 JPEG, одна из нескольких раскладок.

Рисует сама macOS (AppKit через osascript), без сторонних библиотек. Раскладки разные по
настроению (ночь, газета, сигнал, параграф, тетрадь, две половины), чтобы лента не выглядела
однотипной; раскладку поста хранит pick.cover, у старых постов она выводится из id. Новые посты получают
образ из posters.py («образ:палитра»), эти шесть остаются у прежних постов и про запас.
"""
import hashlib
import re
import subprocess
import tempfile
from pathlib import Path

WIDTH, HEIGHT = 1080, 1350
LABEL = 'КОД ПРАВА'
# key -> name shown to the author
STYLES = {'night': 'Ночь', 'paper': 'Газета', 'signal': 'Сигнал', 'section': 'Параграф', 'grid': 'Тетрадь', 'split': 'Две половины'}
DEFAULT_STYLE = 'night'

SCRIPT = r'''
ObjC.import('AppKit');
function run(argv) {
  var title = argv[0], label = argv[1], out = argv[2], style = argv[3] || 'night', W = 1080, H = 1350;
  var rep = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
    null, W, H, 8, 4, true, false, $.NSDeviceRGBColorSpace, 0, 0);
  var ctx = $.NSGraphicsContext.graphicsContextWithBitmapImageRep(rep);
  $.NSGraphicsContext.saveGraphicsState;
  $.NSGraphicsContext.setCurrentContext(ctx);
  function rgb(r, g, b, a) { return $.NSColor.colorWithSRGBRedGreenBlueAlpha(r / 255, g / 255, b / 255, a === undefined ? 1 : a); }
  function box(x, y, w, h, color) { color.setFill; $.NSRectFill($.NSMakeRect(x, y, w, h)); }
  function font(name, size, weight) {
    var f = name ? $.NSFont.fontWithNameSize(name, size) : null;
    if (!f || f.isNil()) f = weight === undefined ? $.NSFont.boldSystemFontOfSize(size) : $.NSFont.systemFontOfSizeWeight(size, weight);
    return f;
  }
  function attrs(f, color, o) {
    o = o || {};
    var p = $.NSMutableParagraphStyle.alloc.init; p.lineBreakMode = $.NSLineBreakByWordWrapping;
    p.lineHeightMultiple = o.lh || 1.08; if (o.center) p.alignment = $.NSTextAlignmentCenter;
    var keys = [$.NSFontAttributeName, $.NSForegroundColorAttributeName, $.NSParagraphStyleAttributeName], vals = [f, color, p];
    if (o.kern) { keys.push($.NSKernAttributeName); vals.push($(o.kern)); }
    return $.NSDictionary.dictionaryWithObjectsForKeys($(vals), $(keys));
  }
  function text(s, x, y, w, h, a) { $(s).drawInRectWithAttributes($.NSMakeRect(x, y, w, h), a); }
  // Largest size at which the title fits the box; drawn from the top (or centred vertically).
  function fit(s, x, y, w, h, name, weight, color, o) {
    o = o || {};
    var size = o.max || 104, a, r;
    for (; size >= (o.min || 48); size -= 4) {
      a = attrs(font(name, size, weight), color, o);
      r = $(s).boundingRectWithSizeOptionsAttributes($.NSMakeSize(w, 10000), $.NSStringDrawingUsesLineFragmentOrigin, a);
      if (r.size.height <= h) break;
    }
    var top = o.middle ? y + (h + r.size.height) / 2 : y + h;
    $(s).drawWithRectOptionsAttributes($.NSMakeRect(x, top - r.size.height, w, r.size.height), $.NSStringDrawingUsesLineFragmentOrigin, a);
    return top - r.size.height;
  }
  var M = 90, IW = W - 2 * M, FOOT = 'Разбор в подписи';

  if (style === 'paper') {          // газетная полоса: кремовая бумага, антиква, красная плашка рубрики
    box(0, 0, W, H, rgb(244, 239, 230));
    box(M, H - 120, IW, 3, rgb(27, 27, 27)); box(M, H - 130, IW, 1, rgb(27, 27, 27));
    text(label, M, H - 200, IW, 50, attrs(font('PTSerif-Bold', 30), rgb(168, 50, 42), {center: true, kern: 8}));
    box(M, H - 230, IW, 1, rgb(27, 27, 27));
    fit(title, M, 300, IW, H - 600, 'PTSerif-Bold', undefined, rgb(27, 27, 27), {max: 100, lh: 1.04});
    box(M, 200, 160, 6, rgb(168, 50, 42));
    text(FOOT, M, 120, IW, 50, attrs(font('PTSerif-Italic', 34), rgb(90, 84, 76)));
  } else if (style === 'signal') {  // сигнал: терракота, сжатый чёрный гротеск капсом, бирка
    box(0, 0, W, H, rgb(196, 69, 44));
    var tag = attrs(font('PTSans-Bold', 28), rgb(255, 255, 255), {kern: 4});
    var tw = $(label).sizeWithAttributes(tag).width;
    box(M, H - 190, tw + 44, 60, rgb(20, 20, 20)); text(label, M + 22, H - 180, tw + 10, 50, tag);
    fit(title.toUpperCase(), M, 280, IW, H - 560, 'HelveticaNeue-CondensedBlack', undefined, rgb(255, 255, 255), {max: 128, min: 56, lh: 0.98});
    box(M, 200, IW, 4, rgb(255, 255, 255, 0.85));
    text(FOOT.toUpperCase(), M, 120, IW, 50, attrs(font('PTSans-Bold', 28), rgb(255, 228, 214), {kern: 3}));
  } else if (style === 'section') { // параграф: уголь, огромный знак § (или ?) янтарём за заголовком
    box(0, 0, W, H, rgb(20, 20, 20));
    var mark = /\?\s*$/.test(title) ? '?' : '§';
    text(mark, W - 450, 660, 450, 660, attrs(font('PTSerif-Bold', 540), rgb(227, 168, 59, 0.92)));
    text(label, M, H - 160, IW, 50, attrs(font('PTSans-Bold', 30), rgb(227, 168, 59), {kern: 6}));
    fit(title, M, 210, IW, 470, 'PTSans-Bold', undefined, rgb(250, 248, 242), {max: 92, lh: 1.06});
    text(FOOT + ' ↓', M, 110, IW, 50, attrs(font('PTSans-Regular', 32), rgb(170, 170, 165)));
  } else if (style === 'grid') {    // тетрадь: клетка, моноширинная бирка маркером, тёмно-синий заголовок
    box(0, 0, W, H, rgb(238, 241, 244));
    for (var gx = 0; gx <= W; gx += 54) box(gx, 0, 1, H, rgb(209, 217, 226));
    for (var gy = 0; gy <= H; gy += 54) box(0, gy, W, 1, rgb(209, 217, 226));
    box(M - 30, 0, 3, H, rgb(214, 92, 92, 0.6));
    var mono = attrs(font('PTMono-Bold', 30), rgb(16, 35, 58), {kern: 2});
    var mw = $(label).sizeWithAttributes(mono).width;
    box(M - 8, H - 186, mw + 16, 52, rgb(255, 216, 77)); text(label, M, H - 180, mw + 10, 50, mono);
    fit(title, M, 260, IW, H - 560, 'PTSans-Bold', undefined, rgb(16, 35, 58), {max: 100, lh: 1.08});
    text('→ ' + FOOT.toLowerCase(), M, 120, IW, 50, attrs(font('PTMono-Regular', 30), rgb(70, 90, 112)));
  } else if (style === 'split') {   // две половины: зелёная шапка с кавычкой, светлый низ с антиквой
    var cut = Math.round(H * 0.36);
    box(0, 0, W, H, rgb(247, 245, 240)); box(0, H - cut, W, cut, rgb(30, 70, 54));
    text(label, M, H - 150, IW, 50, attrs(font('PTSans-Bold', 30), rgb(205, 228, 214), {kern: 6}));
    text('«»', W - 380, H - cut + 20, 360, cut - 40, attrs(font('PTSerif-Bold', 260), rgb(205, 228, 214, 0.28)));
    fit(title, M, 230, IW, H - cut - 330, 'PTSerif-Bold', undefined, rgb(20, 35, 28), {max: 92, lh: 1.06});
    box(M, 180, 100, 5, rgb(30, 70, 54));
    text(FOOT, M, 100, IW, 50, attrs(font('PTSans-Regular', 32), rgb(85, 100, 92)));
  } else {                          // ночь: прежняя фирменная раскладка
    box(0, 0, W, H, rgb(24, 53, 73));
    box(M, H - 190, 120, 10, rgb(8, 126, 131)); box(0, 0, W, 18, rgb(8, 126, 131));
    text(label, M, H - 160, IW, 50, attrs($.NSFont.boldSystemFontOfSize(30), rgb(135, 210, 209)));
    fit(title, M, 260, IW, H - 520, null, 0.62, rgb(255, 255, 255), {max: 104, min: 52});
    text(FOOT + ' ↓', M, 110, IW, 50, attrs($.NSFont.systemFontOfSizeWeight(34, 0.3), rgb(200, 216, 226)));
  }
  $.NSGraphicsContext.restoreGraphicsState;
  var data = rep.representationUsingTypeProperties($.NSBitmapImageFileTypeJPEG, $.NSDictionary.dictionaryWithObjectForKey($(0.9), $.NSImageCompressionFactor));
  data.writeToFileAtomically(out, true);
  return 'ok';
}
'''


def style_of(material):
    """The cover layout of a post: its own pick.cover, or a stable choice from its id for older posts."""
    from .posters import is_auto
    chosen = ((material or {}).get('pick') or {}).get('cover')
    if chosen in STYLES or is_auto(chosen):
        return chosen
    seed = str((material or {}).get('id') or (material or {}).get('title') or '')
    keys = list(STYLES)
    return keys[int(hashlib.sha1(seed.encode()).hexdigest(), 16) % len(keys)] if seed else DEFAULT_STYLE


_EMOJI = re.compile('[\U0001F000-\U0001FAFF☀-➿️‍←-⇿⬀-⯿]')


def clean_title(title):
    return re.sub(r'\s+', ' ', _EMOJI.sub('', title or '')).strip()[:180]


def render_cover(title, label=LABEL, style=DEFAULT_STYLE):
    """Return JPEG bytes of the cover."""
    text = clean_title(title)
    if not text:
        raise ValueError('Для обложки нужен заголовок')
    from . import posters
    if posters.is_auto(style):       # новые посты: образ и палитра из posters.py
        try:
            return posters.render_auto(text, style)
        except ValueError:
            style = DEFAULT_STYLE    # Chrome недоступен: пост не остаётся без картинки
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / 'cover.jpg'
        script = Path(folder) / 'cover.js'
        script.write_text(SCRIPT, encoding='utf-8')
        done = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', str(script), text, label, str(out),
                               style if style in STYLES else DEFAULT_STYLE],
                              capture_output=True, text=True, timeout=60)
        if done.returncode != 0 or not out.is_file():
            raise ValueError('Не удалось нарисовать обложку')
        return out.read_bytes()


def host_on_facebook_page(page_id, token, jpeg, *, timeout=60):
    """Upload the cover to the author's Facebook page as an unpublished photo and return its public CDN address.

    Instagram fetches images only from a public HTTPS address; the page's hidden photo gives one
    without any third-party hosting. The photo never appears in the page feed.
    """
    import http.client, json, uuid
    from urllib.parse import urlencode, urlsplit
    from .tls import tls_context
    if not re.fullmatch(r'[0-9]{1,40}', str(page_id)):
        raise ValueError('Неверная страница Facebook')
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in (('published', 'false'), ('temporary', 'true'), ('access_token', token)):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="source"; filename="cover.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode() + jpeg + b'\r\n')
    body = b''.join(parts) + f'--{boundary}--\r\n'.encode()

    def call(method, path, payload=None, headers=None):
        conn = http.client.HTTPSConnection('graph.facebook.com', 443, timeout=timeout, context=tls_context())
        try:
            conn.request(method, path, body=payload, headers=headers or {})
            response = conn.getresponse()
            data = json.loads(response.read(2_000_000) or b'{}')
            if response.status != 200 or 'error' in data:
                raise ValueError('Facebook не принял обложку: ' + str((data.get('error') or {}).get('message', response.status))[:200])
            return data
        finally:
            conn.close()

    photo = call('POST', f'/v25.0/{page_id}/photos', body, {'Content-Type': 'multipart/form-data; boundary=' + boundary})
    photo_id = str(photo.get('id', ''))
    if not re.fullmatch(r'[0-9]{1,40}', photo_id):
        raise ValueError('Facebook не вернул обложку')
    info = call('GET', f'/v25.0/{photo_id}?' + urlencode({'fields': 'images', 'access_token': token}))
    images = sorted(info.get('images') or [], key=lambda i: i.get('width', 0), reverse=True)
    url = images[0].get('source') if images else None
    if not isinstance(url, str) or urlsplit(url).scheme != 'https':
        raise ValueError('Facebook не дал ссылку на обложку')
    return url
