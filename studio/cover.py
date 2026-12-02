"""Обложка поста для Instagram: заголовок крупным шрифтом на фирменном фоне, 1080×1350 JPEG.

Рисует сама macOS (AppKit через osascript), без сторонних библиотек.
"""
import re
import subprocess
import tempfile
from pathlib import Path

WIDTH, HEIGHT = 1080, 1350
LABEL = 'КОД ПРАВА'

SCRIPT = r'''
ObjC.import('AppKit');
function run(argv) {
  var title = argv[0], label = argv[1], out = argv[2], W = 1080, H = 1350;
  var rep = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
    null, W, H, 8, 4, true, false, $.NSDeviceRGBColorSpace, 0, 0);
  var ctx = $.NSGraphicsContext.graphicsContextWithBitmapImageRep(rep);
  $.NSGraphicsContext.saveGraphicsState;
  $.NSGraphicsContext.setCurrentContext(ctx);
  function rgb(r, g, b) { return $.NSColor.colorWithSRGBRedGreenBlueAlpha(r / 255, g / 255, b / 255, 1); }
  rgb(24, 53, 73).setFill; $.NSRectFill($.NSMakeRect(0, 0, W, H));
  rgb(8, 126, 131).setFill; $.NSRectFill($.NSMakeRect(90, H - 190, 120, 10));
  rgb(8, 126, 131).setFill; $.NSRectFill($.NSMakeRect(0, 0, W, 18));
  function attrs(font, color) {
    var p = $.NSMutableParagraphStyle.alloc.init; p.lineBreakMode = $.NSLineBreakByWordWrapping; p.lineHeightMultiple = 1.08;
    return $.NSDictionary.dictionaryWithObjectsForKeys(
      $([font, color, p]), $([$.NSFontAttributeName, $.NSForegroundColorAttributeName, $.NSParagraphStyleAttributeName]));
  }
  var small = $.NSFont.boldSystemFontOfSize(30);
  $(label).drawInRectWithAttributes($.NSMakeRect(90, H - 160, W - 180, 50), attrs(small, rgb(135, 210, 209)));
  var box = $.NSMakeRect(90, 260, W - 180, H - 520), size = 104, a, r;
  for (; size >= 52; size -= 4) {
    a = attrs($.NSFont.systemFontOfSizeWeight(size, 0.62), rgb(255, 255, 255));
    r = $(title).boundingRectWithSizeOptionsAttributes($.NSMakeSize(box.size.width, 10000), $.NSStringDrawingUsesLineFragmentOrigin, a);
    if (r.size.height <= box.size.height) break;
  }
  var top = box.origin.y + box.size.height;
  $(title).drawWithRectOptionsAttributes($.NSMakeRect(90, top - r.size.height, box.size.width, r.size.height), $.NSStringDrawingUsesLineFragmentOrigin, a);
  $('Разбор — в подписи ↓').drawInRectWithAttributes($.NSMakeRect(90, 110, W - 180, 50), attrs($.NSFont.systemFontOfSizeWeight(34, 0.3), rgb(200, 216, 226)));
  $.NSGraphicsContext.restoreGraphicsState;
  var data = rep.representationUsingTypeProperties($.NSBitmapImageFileTypeJPEG, $.NSDictionary.dictionaryWithObjectForKey($(0.9), $.NSImageCompressionFactor));
  data.writeToFileAtomically(out, true);
  return 'ok';
}
'''

_EMOJI = re.compile('[\U0001F000-\U0001FAFF☀-➿️‍←-⇿⬀-⯿]')


def clean_title(title):
    return re.sub(r'\s+', ' ', _EMOJI.sub('', title or '')).strip()[:180]


def render_cover(title, label=LABEL):
    """Return JPEG bytes of the cover."""
    text = clean_title(title)
    if not text:
        raise ValueError('Для обложки нужен заголовок')
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / 'cover.jpg'
        script = Path(folder) / 'cover.js'
        script.write_text(SCRIPT, encoding='utf-8')
        done = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', str(script), text, label, str(out)],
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
