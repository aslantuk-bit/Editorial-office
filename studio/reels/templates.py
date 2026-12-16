"""Кадры Reels: стиль ролика по посту и HTML-атлас слоёв для одного снимка Chrome.

Атлас — одна высокая страница шириной 1080 px с прозрачным фоном: слои всех сцен стопкой
по вертикали (фон, текст, подсветка, кадры счётчика, фразы субтитров). Chrome снимает её
одним скриншотом, ffmpeg вырезает слои по координатам и собирает анимацию (render.py).

Размер шрифта подбирается здесь же, в Python, по таблице ширин знаков тех шрифтов, что
стоят на этом Mac (замерены в Chrome): от максимума шагом 4 px до 44 px, пока текст сцены
влезает в поле 860×860. Ширины взяты с запасом, поэтому текст на кадре не шире расчётного;
на случай ошибки расчёта страница сама уменьшает шрифт, если блок всё же переполнен.
Случайности нет: одинаковый сценарий даёт одинаковый атлас.
"""
import html
import math
import re

from ..cover import style_of
from .voice import PAUSE

WIDTH, HEIGHT = 1080, 1920
# Безопасная зона Reels: Instagram закрывает верхние 220 px, нижние 420 px и правые 140 px
# (подпись, кнопки, профиль). Всё, что надо прочитать, лежит в x 0–940, y 220–1500.
SAFE_TOP, SAFE_BOTTOM, SAFE_RIGHT = 220, 1500, 940
SIDE = 80                     # поле слева
LAYER_W = SAFE_RIGHT          # ширина слоёв текста (кроме фона)
BOX_W, BOX_H = LAYER_W - SIDE, 860    # поле текста сцены: 860×860
LABEL_TOP = 228               # подпись серии или канала над полем текста
CONTENT_TOP = 290             # верх поля текста в кадре
SUB_W = BOX_W
SUB_MID = 1330                # середина полосы субтитров (1180–1480)
PAD = 28                      # запас сверху и снизу слоя (диакритика, выносные элементы)
GAP = 34
MIN_SIZE, STEP = 44, 4
COUNT_FRAMES = 12
SAFETY = 1.04                 # запас к ширине знаков

POSTER = "Poster, Inter, sans-serif"
INTER = "Inter, sans-serif"
PT_SERIF = "'PT Serif', serif"
PT_SANS = "'PT Sans', sans-serif"
SYSTEM = "system-ui, -apple-system, 'Helvetica Neue', sans-serif"
PT_MONO = "'PT Mono', monospace"

def pick_label() -> str:
    """Название канала над текстом ролика из «Подборки»: brand_label в data/local.json; пусто — без подписи."""
    from ..local_identity import local_identity
    return local_identity()['brand_label']

# Палитры: серия — gen_seriya.py (NAVY, WHITE, HOT, BLUE, MUTED, SOFT); подборка — раскладки cover.py.
_PRESETS = {
    'series': {'bg': '#0e1a2b', 'fg': '#ffffff', 'accent': '#ff6a3d', 'muted': '#8d99ad', 'soft': '#c9d1de',
               'font': POSTER, 'body': INTER, 'quote': PT_SERIF, 'upper': True, 'hl': '#ff6a3d', 'hl_fg': '#ffffff',
               'line': '#2a3a52', 'extra': '#6aaef5'},
    'night': {'bg': '#183549', 'fg': '#ffffff', 'accent': '#87d2d1', 'muted': '#c8d8e2', 'soft': '#c8d8e2',
              'font': SYSTEM, 'body': SYSTEM, 'quote': SYSTEM, 'upper': False, 'hl': '#087e83', 'hl_fg': '#ffffff',
              'line': '#087e83', 'extra': '#087e83'},
    'paper': {'bg': '#f4efe6', 'fg': '#1b1b1b', 'accent': '#a8322a', 'muted': '#5a544c', 'soft': '#3b3732',
              'font': PT_SERIF, 'body': PT_SERIF, 'quote': PT_SERIF, 'upper': False, 'hl': '#a8322a',
              'hl_fg': '#f4efe6', 'line': '#1b1b1b', 'extra': '#a8322a'},
    'signal': {'bg': '#c4452c', 'fg': '#ffffff', 'accent': '#141414', 'muted': '#ffe4d6', 'soft': '#fff3ee',
               'font': POSTER, 'body': PT_SANS, 'quote': PT_SANS, 'upper': True, 'hl': '#141414', 'hl_fg': '#ffffff',
               'line': '#ffffff', 'extra': '#141414'},
    'section': {'bg': '#141414', 'fg': '#faf8f2', 'accent': '#e3a83b', 'muted': '#aaaaa5', 'soft': '#d6d4ce',
                'font': PT_SANS, 'body': PT_SANS, 'quote': PT_SERIF, 'upper': False, 'hl': '#e3a83b',
                'hl_fg': '#141414', 'line': '#e3a83b', 'extra': '#e3a83b'},
    'grid': {'bg': '#eef1f4', 'fg': '#10233a', 'accent': '#c44d4d', 'muted': '#465a70', 'soft': '#2c4058',
             'font': PT_SANS, 'body': PT_SANS, 'quote': PT_SANS, 'upper': False, 'hl': '#ffd84d', 'hl_fg': '#10233a',
             'line': '#d1d9e2', 'extra': '#ffd84d'},
    'split': {'bg': '#f7f5f0', 'fg': '#14231c', 'accent': '#1e4636', 'muted': '#55645c', 'soft': '#2f3d36',
              'font': PT_SERIF, 'body': PT_SANS, 'quote': PT_SERIF, 'upper': False, 'hl': '#cde4d6',
              'hl_fg': '#14231c', 'line': '#1e4636', 'extra': '#1e4636'},
}


def style_for(kind: str, owner: dict) -> dict:
    """Стиль ролика по посту.

    owner — {'title': str, 'series': str | None, 'cover': str | None}:
      series — название серии, если пост из серии: цвета и шрифты обложек серии (gen_seriya.py),
               подпись «Серия: <название>»;
      cover  — раскладка обложки поста подборки (pick.cover: night paper signal section grid split);
               пустая или незнакомая — выбирается по заголовку, как у старых обложек (cover.style_of);
               подпись канала (brand_label из data/local.json).
    kind ('pick' | 'personal') на стиль не влияет: всё решает owner.

    Результат: {'bg','fg','accent','font','label'} и служебные ключи шаблонов: 'layout' (series или
    раскладка обложки), 'muted', 'soft', 'body', 'quote', 'upper', 'hl', 'hl_fg', 'line', 'extra'.
    """
    owner = owner or {}
    series = str(owner.get('series') or '').strip()
    if series:
        title = re.sub(r'^\s*серия\s*:\s*', '', series, flags=re.I).strip() or series      # «Серия: » часто уже в названии
        return {**_PRESETS['series'], 'layout': 'series', 'label': f'Серия: {title}'}
    cover = owner.get('cover') if owner.get('cover') in _PRESETS else None      # образы posters.py роликам незнакомы
    layout = style_of({'pick': {'cover': cover}, 'title': owner.get('title') or ''})
    if layout not in _PRESETS:
        layout = 'night'
    return {**_PRESETS[layout], 'layout': layout, 'label': pick_label()}


# ---------- ширина текста ----------

_CHARS = ' абвгдеёжзийклмнопрстуфхцчшщъыьэюяАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯabcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,:;!?«»"\'-–—()/%+×÷=№§әғқңөұүһіӘҒҚҢӨҰҮҺІ…’“”„*&<>#@[]_·•→−'
_WIDTHS = {  # ширина знака в тысячных em (Chrome measureText, шрифты этого Mac, 13.12.2026)
    'poster': ('260 500 500 499 390 573 481 481 732 466 537 537 513 540 691 520 500 520 520 481 428 463 752 481 547 '
        '503 784 811 564 736 496 482 744 512 556 560 574 447 641 500 500 819 530 595 595 556 603 758 574 556 '
        '574 537 537 462 520 783 536 597 555 856 879 640 804 556 537 833 560 500 520 481 520 481 315 520 520 '
        '258 258 500 258 778 520 500 520 520 352 463 315 520 463 740 481 463 444 556 574 537 574 500 481 556 '
        '574 260 481 556 463 758 592 556 537 556 574 537 462 556 520 778 536 520 481 520 520 520 520 520 520 '
        '520 520 520 520 260 260 260 260 314 500 444 444 481 260 368 500 1000 314 314 333 778 600 600 600 600 '
        '947 520 487 412 535 547 500 481 481 520 258 537 477 582 597 556 520 520 561 260 1000 260 481 481 481 '
        '406 611 600 600 520 800 314 314 500 260 500 1000 600'),
    'inter': ('237 581 609 577 453 661 596 596 864 519 623 623 583 604 812 622 613 613 630 588 510 602 777 580 656 '
        '601 860 888 678 807 590 589 867 578 747 647 662 583 868 607 607 1068 646 762 762 719 750 932 747 771 '
        '747 648 740 667 694 835 738 767 708 989 1017 830 918 663 740 1042 657 581 630 588 630 596 398 632 '
        '623 271 271 580 271 913 623 613 630 630 407 560 366 623 600 850 580 602 573 747 662 740 722 607 587 '
        '750 747 281 584 719 565 932 762 771 648 777 657 655 667 732 747 1038 738 731 664 674 431 630 646 676 '
        '622 649 582 651 649 334 334 334 343 338 560 660 660 552 339 468 500 1000 377 377 388 1016 679 679 '
        '679 679 1102 568 596 453 616 649 613 600 600 623 271 748 583 761 775 771 731 731 708 281 1002 311 '
        '540 532 510 559 672 679 679 649 1016 377 377 476 334 474 954 679'),
    'ptserif': ('270 557 584 573 466 605 537 537 803 498 669 669 594 590 800 664 594 659 609 484 542 528 791 560 667 '
        '604 902 920 635 830 554 513 865 584 729 641 649 543 727 604 604 1023 580 779 779 710 701 930 769 754 '
        '758 640 652 667 684 847 728 780 686 1006 1044 774 930 640 650 1028 690 557 588 484 599 537 372 564 '
        '640 332 320 583 332 924 644 594 609 589 431 452 399 622 539 784 560 528 516 729 649 652 736 604 575 '
        '709 769 372 365 710 583 930 758 754 640 754 697 558 667 715 734 1033 728 698 634 565 565 565 565 565 '
        '565 565 565 565 565 296 306 343 348 344 486 505 505 416 240 414 626 886 375 375 344 848 565 565 565 '
        '565 1172 566 549 466 610 676 594 539 539 640 332 717 562 725 787 754 698 698 686 372 946 308 513 513 '
        '513 463 896 565 565 565 1064 324 324 410 296 487 1000 565'),
    'ptsans': ('253 496 537 505 376 568 508 508 693 432 545 545 489 515 666 537 537 532 540 433 418 478 700 525 559 '
        '505 754 783 539 703 490 459 734 503 605 570 591 458 691 522 522 839 526 666 666 620 623 800 651 670 '
        '639 572 559 568 568 803 633 682 606 861 911 664 798 569 574 897 580 496 536 433 539 508 321 536 545 '
        '269 268 491 294 805 545 537 540 536 351 422 349 538 477 721 525 478 458 605 591 559 647 522 508 609 '
        '651 285 334 620 514 800 657 670 572 670 602 530 568 627 602 862 633 592 539 567 567 567 567 567 567 '
        '567 567 567 567 246 228 269 290 294 454 488 488 402 254 360 660 820 327 326 408 840 527 527 527 527 '
        '1027 530 508 414 527 567 537 491 491 545 269 630 508 635 696 670 592 592 606 285 809 223 396 396 396 '
        '378 814 527 527 567 1059 324 324 444 253 452 1000 527'),
    'comic': ('434 556 526 504 470 593 559 559 683 439 637 637 492 647 734 560 591 647 535 514 471 553 810 590 619 534 '
        '772 793 621 791 492 513 902 505 731 604 630 551 768 625 625 859 601 748 748 633 739 883 768 798 908 533 '
        '619 696 644 615 724 773 617 906 957 760 1075 604 654 1130 628 556 593 514 587 559 508 531 578 280 403 '
        '540 274 777 523 526 535 520 480 487 471 520 486 684 590 553 538 731 630 619 722 625 607 680 768 546 665 '
        '611 551 883 813 798 533 876 640 693 696 737 675 1040 724 635 693 610 610 610 610 610 610 610 610 610 610 '
        '434 434 434 434 238 566 639 639 438 434 610 441 883 366 366 512 820 610 610 610 610 1206 635 444 435 556 '
        '556 500 736 722 537 280 657 593 778 778 778 736 722 749 546 675 226 434 434 430 530 654 610 610 843 931 '
        '376 376 627 610 610 1000 610'),
    'sys': ('195 569 603 563 456 653 576 576 854 548 609 609 582 605 766 604 593 599 614 566 513 563 800 554 641 '
        '586 845 887 647 783 547 563 837 567 718 646 658 557 775 586 586 1029 646 729 729 697 732 877 746 766 '
        '750 637 728 615 671 887 708 793 713 986 1031 760 915 644 730 1032 682 562 611 559 609 569 373 608 '
        '599 252 252 555 255 883 592 587 608 607 382 531 373 592 543 815 547 556 518 711 651 721 707 580 555 '
        '733 740 278 579 670 549 871 719 759 631 759 654 644 608 711 694 979 702 683 636 672 492 615 642 662 '
        '638 664 581 666 664 250 250 250 250 333 548 672 672 473 275 445 592 871 402 402 311 917 661 661 661 '
        '661 1120 672 576 472 588 646 593 543 543 606 259 741 576 711 792 766 689 689 722 285 710 250 446 446 '
        '446 465 712 661 661 650 892 402 402 592 250 445 956 661'),
}
_TABLE = {name: dict(zip(_CHARS, map(int, row.split()))) for name, row in _WIDTHS.items()}
_UNKNOWN = 760
_METRIC = {'Poster': 'poster', 'Inter': 'inter', 'PT Serif': 'ptserif', 'PT Sans': 'ptsans', 'PT Mono': 'ptserif', 'Comic Sans MS': 'comic'}
NBSP = '\u00a0'


def _metric(family):
    first = family.split(',')[0].strip().strip('\'"')
    return _METRIC.get(first, 'sys')


def text_width(text, metric, size, spacing=0.0):
    table = _TABLE[metric]
    units = sum(table[' '] if c == NBSP else table.get(c, _UNKNOWN) for c in text)
    return units / 1000 * size * SAFETY + spacing * size * len(text)


def count_lines(text, metric, size, width, spacing=0.0):
    """Строк при переносе по пробелам (неразрывные пробелы держат слова вместе); None — слово шире поля."""
    total = 0
    space = text_width(' ', metric, size, spacing)
    for para in text.split('\n'):
        line, lines = None, 1
        for word in [w for w in para.split(' ') if w]:
            w = text_width(word, metric, size, spacing)
            if w > width:
                return None
            if line is None:
                line = w
            elif line + space + w <= width:
                line += space + w
            else:
                lines, line = lines + 1, w
        total += lines
    return total


# ---------- текст ----------

_SHORT = ('и|в|во|с|со|к|ко|о|об|на|по|не|ни|за|до|от|из|для|без|при|а|но|у|что|их|его|её|это|как|или|же|'
          'бы|ли|то|ст|п|пп|ч')
_UNITS = r'млн|млрд|тыс\.?|тенге|МРП|МЗП|ЕТЖ|АЕК|%|процент\w*|год\w*|лет|дн\w*|месяц\w*|раз\w*'


def _clean(text):
    text = str(text or '').replace('\r', '')
    text = re.sub(r'[ \t\f\v\u2000-\u200b\u202f\u205f\u3000]+', ' ', text)
    return '\n'.join(part.strip() for part in text.split('\n')).strip()


def bind(text):
    """Неразрывные пробелы: короткое слово с последующим, число с единицей, тысячи."""
    text = _clean(text)
    text = re.sub(r'(?<=\d) (?=\d{3}\b)', NBSP, text)
    text = re.sub(rf'(?<=\d) (?=(?:{_UNITS})(?!\w))', NBSP, text)
    text = re.sub(rf'(?<![\w-])({_SHORT}) ', lambda m: m.group(1) + NBSP, text, flags=re.I)
    return re.sub(r' (?=[—–]\s)', NBSP, text)


def _esc(text):
    return html.escape(text, quote=False).replace('\n', '<br>')


def _marked(text, marks):
    """HTML текста с <mark> вокруг выделенных слов (первое вхождение, без учёта кавычек и пробелов)."""
    spans = []
    for mark in marks or []:
        words = re.findall(r'[^\s«»"“”„]+', str(mark or ''))
        if not words:
            continue
        pattern = r'[\s«»"“”„]+'.join(re.escape(w) for w in words)
        found = re.search(pattern, text) or re.search(pattern, text, re.I)
        if found and not any(found.start() < b and a < found.end() for a, b in spans):
            spans.append((found.start(), found.end()))
    out, pos = [], 0
    for a, b in sorted(spans):
        out += [_esc(text[pos:a]), '<mark>', _esc(text[a:b]), '</mark>']
        pos = b
    out.append(_esc(text[pos:]))
    return ''.join(out)


def _quoted(text):
    text = _clean(text)
    if text and text[0] not in '«"“„':
        text = f'«{text}»'
    return text


# ---------- субтитры ----------

_JOINERS = {w.lower() for w in _SHORT.split('|')} | {'чтобы', 'если', 'когда', 'который', 'которая', 'которые',
                                                      'потому', 'поэтому', 'зато', 'однако', 'либо', 'где'}


def split_phrases(text):
    """Голос сцены по фразам 3–6 слов: разрыв лучше после точки или запятой, хуже — внутри словосочетания."""
    words = _clean(text).split()
    n = len(words)
    if n <= 6:
        return [' '.join(words)] if words else []

    def ends_sentence(word):
        return re.search(r'[.!?…]["»)]?$', word) is not None

    def cut(i):            # цена разрыва после слова i-1
        prev, nxt = words[i - 1], words[i].lower().strip('«"(')
        if ends_sentence(prev):
            return 0.0
        if nxt in ('—', '–'):
            return 4.0     # тире не начинает фразу
        if re.search(r'[,;:]["»)]?$', prev) or prev in ('—', '–'):
            return 0.5
        if prev.lower().strip('«"(') in _JOINERS:
            return 6.0
        if nxt in _JOINERS:
            return 1.0
        return 3.0

    best = {0: (0.0, [])}
    for end in range(3, n + 1):
        options = []
        for size in range(3, 7):
            start = end - size
            if start in best:
                inside = sum(ends_sentence(w) for w in words[start:end - 1])     # конец предложения внутри фразы
                cost = best[start][0] + 0.25 * (size - 4.5) ** 2 + (cut(start) if start else 0) + 4 * inside
                options.append((cost, best[start][1] + [end]))
        if options:
            best[end] = min(options)
    ends = best[n][1]
    return [' '.join(words[a:b]) for a, b in zip([0] + ends[:-1], ends)]


# ---------- блоки сцены ----------

class _Block:
    def __init__(self, cls, text, family, top, low=None, lh=1.2, upper=False, spacing=0.0, nowrap=False,
                 inner=None, slot=False):
        self.cls, self.family, self.top, self.low = cls, family, top, top if low is None else low
        self.lh, self.upper, self.spacing, self.nowrap, self.slot = lh, upper, spacing, nowrap, slot
        self.text = text
        self.inner = inner if inner is not None else _esc(text)
        self.size = top
        self.height = 0

    def measure(self, size, width=BOX_W):
        text = self.text.upper() if self.upper else self.text
        metric = _metric(self.family)
        if self.nowrap:
            lines = 1 if text_width(text, metric, size, self.spacing) <= width else None
        else:
            lines = count_lines(text, metric, size, width, self.spacing)
        return None if lines is None else lines * math.ceil(size * self.lh)


def _fit(blocks, width=BOX_W, room=BOX_H, gap=GAP):
    """Подбор шрифтов сцены: шаг 4 px вниз до минимума блока (44 px у основного текста).

    Сначала каждый блок по ширине сам по себе (число в одну строку, слова не шире поля), потом все
    вместе по высоте, пока сцена не влезет в 860×860. False — не влезает и на минимуме.
    """
    tops = []
    for b in blocks:
        size = b.top
        while b.measure(size, width) is None and size - STEP >= b.low:
            size -= STEP
        tops.append(size)
    for step in range(0, 200):
        sizes = [max(b.low, top - STEP * step) for b, top in zip(blocks, tops)]
        heights = [b.measure(s, width) for b, s in zip(blocks, sizes)]
        if None not in heights and sum(heights) + gap * (len(blocks) - 1) <= room:
            for b, s, h in zip(blocks, sizes, heights):
                b.size, b.height = s, h
            return True
        if all(s == b.low for b, s in zip(blocks, sizes)):
            return False
    return False


def _head(st, cls, text, top):
    return _Block(cls, bind(text), st['font'], top, MIN_SIZE, lh=1.0 if st['upper'] else 1.08, upper=st['upper'])


def _tag(st, cls, text):
    return _Block(cls, text, st['body'], 30, lh=1.2, upper=True, spacing=0.1)


def _ref(st, text):
    return _Block('ref', bind(text), st['body'], 34, lh=1.25)


OUTRO_LINE = 'Подробный разбор — в посте'


def _outro_headline(st, screen, voice):
    """Только вывод: без «Подробный разбор — в посте» и без названия серии, одна первая строка или предложение."""
    text = screen or voice
    text = re.sub(r'Подробн\w*\s+разбор\s*[—–-]\s*в\s+посте\.?', ' ', text, flags=re.I)
    label = st.get('label') or ''
    for name in (label, re.sub(r'^Серия:\s*', '', label)):
        if name:
            text = re.sub(re.escape(name) + r'\.?', ' ', text, flags=re.I)
    text = re.sub(r'Серия:?\s*', ' ', text, flags=re.I) if label.startswith('Серия') else text
    lines = [l.strip(' .—–-\t') for l in re.split(r'[\n\r]+', text) if l.strip(' .—–-\t')]
    first = lines[0] if lines else ''
    m = re.match(r'(.+?[.!?…])(?:\s|$)', first)
    first = (m.group(1) if m else first).strip()
    return first or voice.strip() or OUTRO_LINE


def _scene_blocks(st, scene):
    """Блоки текста сцены сверху вниз; у number одно место пустое — там счётчик."""
    kind = scene.get('type')
    p = scene.get('params') if isinstance(scene.get('params'), dict) else {}
    screen = _clean(scene.get('screen'))
    out = []
    if kind == 'outro':
        out.append(_head(st, 'outro', _outro_headline(st, screen, _clean(scene.get('voice'))), 112))
        out.append(_Block('label', bind(OUTRO_LINE), st['body'], 48, MIN_SIZE, lh=1.2))     # серию не повторяем: она в шапке
        return out
    if kind == 'hook':
        text = screen or _clean(scene.get('voice'))
        out.append(_head(st, 'title', text, 140))
        return out
    if screen and kind != 'number':     # у number сцена — это число и подпись; заголовок повторял бы их
        out.append(_head(st, 'screen', screen, 64))
    if kind == 'number':
        value = _clean(p.get('value'))
        slot = _Block('num', bind(value), st['font'], 300, MIN_SIZE, lh=1.0, upper=st['upper'], nowrap=True, slot=True)
        slot.raw = value
        out.append(slot)
        if _clean(p.get('label')):
            out.append(_Block('label', bind(p['label']), st['body'], 56, MIN_SIZE, lh=1.2))
    elif kind == 'quote':
        text = bind(_quoted(p.get('text')))
        out.append(_Block('quote', text, st['quote'], 84, MIN_SIZE, lh=1.22, inner=_marked(text, p.get('highlight'))))
        if _clean(p.get('ref')):
            out.append(_ref(st, p['ref']))
    elif kind == 'compare':
        for tag, key, marks in (('По-русски', 'ru', 'highlight_ru'), ('Қазақша', 'kk', 'highlight_kk')):
            if _clean(p.get(key)):
                text = bind(_quoted(p.get(key)))
                out.append(_tag(st, 'tag', tag))
                out.append(_Block('quote', text, st['quote'], 64, MIN_SIZE, lh=1.22, inner=_marked(text, p.get(marks))))
        if _clean(p.get('ref')):
            out.append(_ref(st, p['ref']))
    elif kind == 'myth':
        out.append(_tag(st, 'tag', 'Говорят'))
        out.append(_Block('myth', bind(_quoted(p.get('myth'))), st['quote'], 64, MIN_SIZE, lh=1.22))
        out.append(_tag(st, 'tag hot', 'В кодексе'))
        out.append(_Block('norm', bind(p.get('norm')), st['quote'], 64, MIN_SIZE, lh=1.22))
    elif kind == 'calc':
        for row in p.get('rows') if isinstance(p.get('rows'), list) else []:
            row = row if isinstance(row, dict) else {}
            if _clean(row.get('label')):
                out.append(_Block('ref', bind(row['label']), st['body'], 34, lh=1.25))
            text, inner = _expression(row)
            out.append(_Block('calc', text, st['font'], 76, MIN_SIZE, lh=1.1, upper=st['upper'], inner=inner))
    return out


_OPS = {'+': '+', '-': '−', '−': '−', '×': '×', '*': '×', '÷': '÷', '/': '÷'}


def _expression(row):
    a, b, op = _clean(row.get('a')), _clean(row.get('b')), str(row.get('op') or '').strip()
    result = _clean(row.get('result'))
    left = f'{b.rstrip("% ")}% от {a}' if op == '%' else f'{a} {_OPS.get(op, op)} {b}'
    left = bind(left)
    text = f'{left} = {bind(result)}' if result else left
    inner = _esc(left) + (f' = <b>{_esc(bind(result))}</b>' if result else '')
    return text, inner


# ---------- счётчик ----------

_NUMBER = re.compile(r'(\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:([.,])(\d+))?')


def counter_values(value, frames=COUNT_FRAMES):
    """Кадры счётчика от 0 до значения (последний — значение как есть); без числа — одно значение."""
    found = _NUMBER.search(value)
    if not found:
        return [value]
    head, tail = value[:found.start()], value[found.end():]
    digits, mark, frac = found.group(1), found.group(2) or '', found.group(3) or ''
    sep = next((c for c in digits if not c.isdigit()), '')
    target = float(re.sub(r'\D', '', digits) + ('.' + frac if frac else ''))
    out = []
    for k in range(frames - 1):
        share = 1 - (1 - k / (frames - 1)) ** 2          # быстро в начале, плавно к концу
        whole, _, part = f'{target * share:.{len(frac)}f}'.partition('.')
        if sep:
            whole = f'{int(whole):,}'.replace(',', sep)
        out.append(head + whole + (mark + part if frac else '') + tail)
    return out + [value]


# ---------- атлас ----------

def _css(st):
    upper = 'uppercase' if st['upper'] else 'none'
    head_weight = 900 if 'Poster' in st['font'] else 800 if 'system-ui' in st['font'] else 700
    return f"""
@font-face {{ font-family: Poster; src: local("HelveticaNeue-CondensedBlack"), local("Helvetica Neue Condensed Black"); }}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ background: transparent; width: {WIDTH}px; overflow: hidden; }}
body {{ font-family: {st['body']}; color: {st['fg']}; font-variant-numeric: lining-nums; -webkit-font-smoothing: antialiased;
  font-kerning: normal; hyphens: none; overflow-wrap: normal; }}
.layer {{ position: relative; width: {LAYER_W}px; overflow: hidden; padding: {PAD}px 0 {PAD}px {SIDE}px; display: flex;
  flex-direction: column; gap: {GAP}px; }}
.layer > div {{ width: {BOX_W}px; flex: none; }}
.title, .outro, .screen, .num, .calc, .brand {{ font-family: {st['font']}; font-weight: {head_weight};
  text-transform: {upper}; letter-spacing: .005em; text-wrap: balance; }}
.num {{ color: {st['accent']}; white-space: nowrap; font-variant-numeric: tabular-nums lining-nums; }}
.brand {{ color: {st['accent']}; }}
.quote, .myth, .norm {{ font-family: {st['quote']}; font-weight: 700; }}
.myth {{ color: {st['muted']}; }}
.label {{ font-weight: 600; color: {st['soft']}; }}
.ref {{ font-weight: 600; color: {st['muted']}; }}
.calc b {{ color: {st['accent']}; font-weight: inherit; }}
.tag {{ font-weight: 700; letter-spacing: .1em; text-transform: uppercase; color: {st['muted']}; }}
.tag.hot {{ color: {st['accent']}; }}
mark {{ background: none; color: inherit; padding: 0 .08em; margin: 0 -.08em; border-radius: .12em;
  -webkit-box-decoration-break: clone; box-decoration-break: clone; }}
.ghost, .ghost *:not(mark) {{ color: transparent !important; }}
.ghost mark {{ background: {st['hl']}; color: {st['hl_fg']} !important; }}
.sub {{ padding: {PAD}px 0 {PAD}px {SIDE}px; }}
.sub > div {{ width: {SUB_W}px; font-family: {st['body']}; font-weight: 700; text-align: center; color: {st['fg']};
  text-wrap: balance; }}
.bg {{ width: {WIDTH}px; background: {st['bg']}; padding: 0; display: block; }}
.bg .label-mark {{ position: absolute; left: {SIDE}px; top: {LABEL_TOP}px; width: auto; max-width: {BOX_W}px; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; font-family: {st['body']}; font-size: 28px; font-weight: 600;
  color: {st['muted']}; }}
{_LAYOUT_CSS.get(st['layout'], '').format(**st)}
"""


_LAYOUT_CSS = {
    'series': """
.bg::before {{ content: ""; position: absolute; right: -260px; top: -260px; width: 820px; height: 820px; border-radius: 50%;
  background: radial-gradient(circle, color-mix(in srgb, {accent} 16%, transparent) 0%, transparent 70%); }}
.bg .rule {{ position: absolute; left: 90px; right: 90px; top: 150px; height: 3px; background: {accent}; }}
""",
    'night': """
.bg .rule {{ position: absolute; left: 90px; top: 150px; width: 120px; height: 10px; background: {line}; }}
.bg .foot {{ position: absolute; left: 0; right: 0; bottom: 0; height: 18px; background: {line}; }}
.bg .label-mark {{ color: {accent}; }}
""",
    'paper': """
.bg .rule {{ position: absolute; left: 90px; right: 90px; top: 120px; height: 3px; background: {line}; }}
.bg .rule2 {{ position: absolute; left: 90px; right: 90px; top: 130px; height: 1px; background: {line}; }}
.bg .foot {{ position: absolute; left: 90px; top: 160px; width: 160px; height: 6px; background: {accent}; }}
.bg .label-mark {{ font-family: 'PT Serif', serif; font-weight: 700; letter-spacing: .2em; text-transform: uppercase; color: {accent}; }}
""",
    'signal': """
.bg .rule {{ position: absolute; left: 90px; right: 90px; top: 150px; height: 4px; background: rgba(255,255,255,.85); }}
.bg .label-mark {{ background: {accent}; color: #ffffff; padding: 4px 14px; font-family: 'PT Sans', sans-serif;
  font-weight: 700; letter-spacing: .12em; text-transform: uppercase; }}
""",
    'section': """
.bg .mark {{ position: absolute; right: 40px; top: 60px; font-family: 'PT Serif', serif; font-weight: 700; font-size: 560px;
  line-height: 1; color: {accent}; opacity: .16; }}
.bg .rule {{ position: absolute; left: 90px; top: 150px; width: 120px; height: 6px; background: {accent}; }}
.bg .label-mark {{ color: {accent}; letter-spacing: .12em; text-transform: uppercase; font-weight: 700; }}
""",
    'grid': """
.bg {{ background-image: linear-gradient(to right, {line} 1px, transparent 1px),
  linear-gradient(to bottom, {line} 1px, transparent 1px); background-size: 54px 54px; }}
.bg .rule {{ position: absolute; left: 60px; top: 0; bottom: 0; width: 3px; background: rgba(214,92,92,.6); }}
.bg .label-mark {{ background: {hl}; color: {fg}; padding: 6px 12px; font-family: 'PT Mono', monospace; font-weight: 700; }}
""",
    'split': """
.bg .band {{ position: absolute; left: 0; right: 0; top: 0; height: 190px; background: {accent}; }}
.bg .mark {{ position: absolute; right: 60px; top: -10px; font-family: 'PT Serif', serif; font-weight: 700; font-size: 220px;
  line-height: 1; color: rgba(205,228,214,.28); }}
.bg .label-mark {{ color: {accent}; letter-spacing: .1em; text-transform: uppercase; font-weight: 700; }}
""",
}

_LAYOUT_HTML = {
    'series': '<i class="rule"></i>',
    'night': '<i class="rule"></i><i class="foot"></i>',
    'paper': '<i class="rule"></i><i class="rule2"></i><i class="foot"></i>',
    'signal': '<i class="rule"></i>',
    'section': '<i class="mark">§</i><i class="rule"></i>',
    'grid': '<i class="rule"></i>',
    'split': '<i class="band"></i><i class="mark">«»</i>',
}

# Страница сама уменьшает шрифт блока, если он всё же не влез (запасной путь к расчёту в Python).
_FIT_JS = """<script>
document.fonts.ready.then(function () {
  document.querySelectorAll('[data-fit]').forEach(function (el) {
    var size = parseFloat(el.style.fontSize), ratio = parseFloat(el.style.lineHeight) / size;
    var box = el.style.height;
    el.style.height = 'auto';
    while ((el.offsetHeight > parseFloat(box) + 1 || el.scrollWidth > el.clientWidth + 1) && size > 24) {
      size -= 2; el.style.fontSize = size + 'px'; el.style.lineHeight = Math.ceil(size * ratio) + 'px';
      el.dataset.shrunk = size;
    }
    el.style.height = box;
  });
});
</script>"""


def _block_html(b, hide=False):
    inner = '' if hide else b.inner
    lh = math.ceil(b.size * b.lh)
    return (f'<div class="{b.cls}" data-fit style="font-size:{b.size}px;line-height:{lh}px;height:{b.height}px">'
            f'{inner}</div>')


def _layer(content, height, cls='layer'):
    return f'<section class="{cls}" style="height:{height}px">{content}</section>'


def atlas_html(script, durations, style):
    """Один HTML шириной 1080 px со всеми слоями ролика стопкой и список слоёв.

    Слой: {'scene': i, 'name': 'bg'|'text'|'accent'|'sub-<k>'|'count-<k>', 'y': верх в атласе, 'h': высота,
    'w': ширина (от левого края), 'at': верх в кадре}; все слои, кроме фона, лежат в безопасной зоне Reels; у субтитров ещё 'text', 'a', 'b' (секунды от начала сцены), у счётчика 'text'.
    Фон один на ролик: его запись повторяется у каждой сцены с теми же y и h.
    Текст, который не влезает в 860×860 даже при 44 px, — ValueError('Слишком длинно: сцена N') (N с 1).
    """
    if (style or {}).get('look') in ('cartoon', 'kinetic'):     # другие оформления — в looks.py
        from . import looks
        return looks.atlas_html(script, durations, style)
    st = {**_PRESETS['night'], 'layout': 'night', 'label': pick_label(), **(style or {})}
    if st['layout'] not in _PRESETS:
        st['layout'] = 'series' if 'Poster' in st['font'] else 'night'
    scenes = script.get('scenes') or []
    if len(durations) != len(scenes):
        raise ValueError('Длительности не совпадают со сценами')
    parts, layers = [], []
    y = 0

    def add(scene, name, content, height, at, cls='layer', **extra):
        nonlocal y
        parts.append(_layer(content, height, cls))
        layers.append({'scene': scene, 'name': name, 'y': y, 'h': height, 'w': LAYER_W, 'at': int(at), **extra})
        y += height

    label = f'<div class="label-mark">{_esc(st["label"])}</div>' if st.get('label') else ''
    parts.append(_layer(_LAYOUT_HTML.get(st['layout'], '') + label, HEIGHT, 'layer bg'))
    bg = {'name': 'bg', 'y': 0, 'h': HEIGHT, 'w': WIDTH, 'at': 0}
    y = HEIGHT

    for i, (scene, seconds) in enumerate(zip(scenes, durations)):
        scene = scene if isinstance(scene, dict) else {}
        layers.append({'scene': i, **bg})
        blocks = _scene_blocks(st, scene)
        if blocks and not _fit(blocks):
            raise ValueError(f'Слишком длинно: сцена {i + 1}')
        content = sum(b.height for b in blocks) + GAP * max(0, len(blocks) - 1)
        height = content + 2 * PAD
        at = CONTENT_TOP + (BOX_H - content) // 2 - PAD
        if blocks:
            add(i, 'text', ''.join(_block_html(b, hide=b.slot) for b in blocks), height, at)
            if any('<mark>' in b.inner for b in blocks):
                add(i, 'accent', ''.join(_block_html(b, hide=b.slot) for b in blocks), height, at, 'layer ghost')
        slot = next((b for b in blocks if b.slot), None)
        if slot:
            offset = PAD
            for b in blocks:
                if b is slot:
                    break
                offset += b.height + GAP
            for k, value in enumerate(counter_values(slot.raw)):
                b = _Block('num', bind(value), slot.family, slot.size, lh=slot.lh, upper=slot.upper, nowrap=True)
                b.size, b.height = slot.size, slot.height
                add(i, f'count-{k}', _block_html(b), slot.height + 2 * PAD, at + offset - PAD, text=value)
        for k, (phrase, a, b) in enumerate(_phrase_times(scene.get('voice'), seconds)):
            block = _Block('', bind(phrase), st['body'], 60, MIN_SIZE, lh=1.18)
            for size in range(60, MIN_SIZE - 1, -STEP):
                block.size, block.height = size, block.measure(size, SUB_W) or 0
                if block.height and block.height <= 2 * math.ceil(size * 1.18):
                    break
            if not block.height:
                block.height = 3 * math.ceil(block.size * 1.18)
            h = block.height + 2 * PAD
            add(i, f'sub-{k}', _block_html(block), h, SUB_MID - h // 2, 'layer sub', text=phrase, a=a, b=b)

    doc = (f'<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><style>{_css(st)}</style></head>'
           f'<body><main id="atlas">{"".join(parts)}</main>{_FIT_JS}</body></html>')
    return doc, layers


def _phrase_times(voice, seconds):
    """Фразы субтитров со временем показа: по доле знаков в длительности звука; последняя — до конца сцены."""
    phrases = split_phrases(voice)
    if not phrases:
        return []
    sound = seconds - PAUSE if seconds > PAUSE * 2 else seconds
    total = sum(len(p) for p in phrases)
    out, done = [], 0
    for k, phrase in enumerate(phrases):
        a = round(sound * done / total, 3)
        done += len(phrase)
        b = round(seconds, 3) if k == len(phrases) - 1 else round(sound * done / total, 3)
        out.append((phrase, a, b))
    return out
