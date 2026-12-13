"""Publication plan: a weekly calendar of pick posts, weekly time windows and due publishing."""
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Almaty')
# Окна по умолчанию: 08:00 и 18:00 в будни (решение автора 08.12.2026; было 10:00).
DEFAULT_SLOTS = {str(d): ['08:00', '18:00'] for d in range(5)}
LATE = timedelta(hours=12)      # a plan missed by longer than this is not sent blindly
# Отказ площадки до отправки («failed», не «unknown») безопасно повторить: поста там нет.
RESEND_TRIES = 3
RESEND_GAP = timedelta(minutes=5)
_TIME = re.compile(r'([01][0-9]|2[0-3]):[0-5][0-9]')


def local_now():
    return datetime.now(TZ)


def validate_template(data):
    slots = (data or {}).get('slots') if isinstance(data, dict) else None
    if not isinstance(slots, dict) or set(slots) - {str(i) for i in range(7)}:
        raise ValueError('Неверные окна недели')
    clean = {}
    for day, times in slots.items():
        if not isinstance(times, list) or len(times) > 6 or not all(isinstance(t, str) and _TIME.fullmatch(t) for t in times):
            raise ValueError('Время окна — ЧЧ:ММ, не больше шести окон в день')
        if times:
            clean[day] = sorted(set(times))
    return clean


def parse_at(value):
    """'YYYY-MM-DDTHH:MM' in Almaty time → aware datetime."""
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T([01][0-9]|2[0-3]):[0-5][0-9]', value):
        raise ValueError('Время публикации — ГГГГ-ММ-ДДTЧЧ:ММ')
    return datetime.fromisoformat(value).replace(tzinfo=TZ)


def local_day(stamp):
    """UTC ISO stamp → Almaty date string."""
    try:
        return datetime.fromisoformat(stamp).astimezone(TZ)
    except (TypeError, ValueError):
        return None


class Plan:
    def __init__(self, app):
        self.app = app
        self.store = app.store
        self._resends = {}          # id -> (попыток, когда последняя)

    def template(self):
        return self.store.setting('publish_slots', DEFAULT_SLOTS)

    def save_template(self, data):
        slots = validate_template(data)
        self.store.set_setting('publish_slots', slots)
        return slots

    def picks(self):
        return [m for m in self.store.list() if m.get('pick') and not m.get('archived_at')]

    def schedule(self, id, at):
        if at == 'now':
            self.store.set_pick_plan(id, None)
            return self.app.publish_pick(id, self.store.get(id)['revision'])
        if at is None:
            return self.store.set_pick_plan(id, None)
        when = parse_at(at)
        if when < local_now() - timedelta(minutes=1):
            raise ValueError('Это время уже прошло. Выберите будущий час')
        saved = self.store.set_pick_plan(id, when.strftime('%Y-%m-%dT%H:%M'))
        return self._with_reel_warning(id, saved, when)

    def _with_reel_warning(self, id, saved, when):
        """Пост поставлен на день запланированного или вышедшего в Instagram ролика: план сохранён, рядом предупреждение."""
        reels = self.reels()
        day = when.strftime('%Y-%m-%d')
        try:
            reel = reels.store.get('pick', id) if reels else None
            instagram = 'instagram' in (reel.get('platforms') or ['instagram', 'facebook']) if reel else False
            if reel and instagram and reel.get('status') == 'planned' and reel.get('plan_at') and reel['plan_at'][:10] == day \
                    and reel.get('same_day_confirmed') != day:     # автор уже подтвердил этот день: не напоминаем
                return {**saved, 'reel_same_day': {'at': reel['plan_at'],
                                                   'suggest': self.suggest_reel_slot(when.date(), local_now())}}
            ig = ((reel or {}).get('deliveries') or {}).get('instagram') or {}
            out = local_day(ig.get('at')) if ig.get('status') == 'published' else None
            if out and out.date().isoformat() == day:
                return {**saved, 'reel_same_day': {'at': out.strftime('%Y-%m-%dT%H:%M'), 'published': True}}
        except Exception:
            pass
        return saved

    # --- ролики ---------------------------------------------------------------------------
    def reels(self):
        reels = getattr(self.app, 'reels', None)
        return reels if reels is not None and hasattr(reels, 'store') else None

    def reel_items(self):
        """Ролики с датой: {'kind':'reel', ...} для недели; ролик без поста пропускается."""
        reels = self.reels()
        out = []
        for r in (reels.store.all() if reels else []):
            if not r.get('plan_at') or r.get('status') not in ('planned', 'waiting_date', 'failed', 'published'):
                continue
            try:
                post = reels.owner(r['kind'], r['owner_id'])
            except Exception:
                continue
            item = {'kind': 'reel', 'owner_kind': r['kind'], 'id': r['owner_id'], 'title': post['title'],
                    'state': r['status'], 'at': r['plan_at'], 'error': r.get('error'),
                    'suggest_at': r.get('suggest_at')}
            if r['status'] in ('planned', 'waiting_date'):
                try:
                    item['conflict'] = bool(self.reel_conflict(r['kind'], r['owner_id'], r['plan_at'])
                                            and r.get('same_day_confirmed') != r['plan_at'][:10])
                except Exception:
                    item['conflict'] = False
            out.append(item)
        return out

    def _taken_times(self):
        taken = {m['pick']['plan_at'] for m in self.picks() if m['pick'].get('plan_at') and m['status'] != 'approved'}
        taken |= {i['at'] for i in self.reel_items() if i['state'] in ('planned', 'waiting_date')}
        return taken

    def suggest_reel_slot(self, post_day, now):
        """Ближайший свободный слот шаблона за 1-3 дня до поста, не раньше now.

        Не нашёлся — первый свободный слот шаблона в ближайшие 14 дней, кроме дня поста; такой слот может оказаться
        и после поста: окно до поста кончилось. Слотов в шаблоне нет совсем — 10:00 первого дня, где это время не занято
        и это не день поста (в пределах месяца)."""
        now = now.astimezone(TZ) if now.tzinfo else now.replace(tzinfo=TZ)
        slots = self.template()
        taken = self._taken_times()
        today = now.date()

        def free(day):
            for t in sorted(slots.get(str(day.weekday()), [])):
                at = f'{day.isoformat()}T{t}'
                if at not in taken and parse_at(at) > now:
                    yield at
        if isinstance(post_day, datetime):
            post_day = post_day.date()
        if post_day and post_day > today:
            for back in (3, 2, 1):
                day = post_day - timedelta(days=back)
                if day >= today:
                    for at in free(day):
                        return at
        for ahead in range(1, 15):
            day = today + timedelta(days=ahead)
            if day == post_day:
                continue
            for at in free(day):
                return at
        for ahead in range(1, 31):
            day = today + timedelta(days=ahead)
            at = f'{day.isoformat()}T10:00'
            if day != post_day and at not in taken:
                return at
        return f'{(today + timedelta(days=1)).isoformat()}T10:00'

    def post_facts(self, kind, owner_id):
        """Дни (местные, ISO), когда пост вышел или запланирован. KeyError, если поста нет."""
        reels = self.reels()
        post = reels.owner(kind, owner_id)
        days = set()
        stamps = [post.get('published_at')]
        if kind == 'personal':
            # день поста в Instagram — только отправка туда; отметка «опубликован» (в том числе в личном Facebook) не в счёт
            stamps = []
            instagram = (self.app.personal.get(owner_id).get('deliveries') or {}).get('instagram') or {}
            if instagram.get('status') == 'published':
                stamps.append(instagram.get('at'))
        for stamp in stamps:
            when = local_day(stamp)
            if when:
                days.add(when.date().isoformat())
        if post.get('plan_at'):
            days.add(post['plan_at'][:10])
        return days

    def reel_conflict(self, kind, owner_id, at, platforms=None):
        """Instagram: в тот же местный день вышел или запланирован пост того же материала.
        platforms — площадки, которые выбираются сейчас; иначе сохранённые у ролика."""
        reels = self.reels()
        reel = reels.store.get(kind, owner_id) if reels else None
        if platforms is None:
            platforms = (reel or {}).get('platforms') or ['instagram', 'facebook']
        if 'instagram' not in platforms:
            return False
        return at[:10] in self.post_facts(kind, owner_id)

    def view(self, start=None):
        today = local_now().date()
        try:
            first = date.fromisoformat(start) if start else today
        except ValueError:
            raise ValueError('Неверная дата недели')
        first -= timedelta(days=first.weekday())
        days = [first + timedelta(days=i) for i in range(7)]
        slots = self.template()
        busy = {}
        for m in self.picks():
            busy[m['id']] = (self.store.active_job(m['id']) or {}).get('task')
        items, queue = [], []
        for m in self.picks():
            pick = m['pick']
            card = {'id': m['id'], 'revision': m['revision'], 'title': m['title'], 'category': m.get('category'),
                    'chars': len(m.get('body') or ''), 'origin_url': m.get('origin_url'),
                    'body': (m.get('body') or '')[:400], 'created_at': m.get('created_at'),
                    'langs': pick.get('langs'), 'has_kk': bool((m.get('kk_body') or '').strip()),
                    'deliveries': pick.get('deliveries') or {}, 'delivering': busy.get(m['id']) == 'deliver_pick'}
            if m['status'] == 'approved':
                when = local_day(pick.get('published_at'))
                if when:
                    items.append({**card, 'state': 'published', 'at': when.strftime('%Y-%m-%dT%H:%M')})
            elif pick.get('plan_at'):
                state = 'missed' if pick.get('plan_missed') else 'planned'
                items.append({**card, 'state': state, 'at': pick['plan_at']})
                if state == 'missed':
                    queue.append({**card, 'missed_at': pick['plan_at']})
            else:
                queue.append(card)
        queue.sort(key=lambda c: c.get('created_at') or '', reverse=True)
        reel_items = self.reel_items()
        week = []
        for d in days:
            key = d.isoformat()
            week.append({'date': key, 'weekday': d.weekday(), 'today': d == today, 'past': d < today,
                         'slots': slots.get(str(d.weekday()), []),
                         'items': sorted([i for i in items + reel_items if i['at'][:10] == key], key=lambda i: i['at'])})
        in_week = [i for day in week for i in day['items'] if i.get('kind') != 'reel']
        planned_all = [i for i in items if i['state'] == 'planned']
        nxt = min(planned_all, key=lambda i: i['at'], default=None)
        stats = {'published': sum(i['state'] == 'published' for i in in_week),
                 'planned': sum(i['state'] == 'planned' for i in in_week),
                 'queue': len(queue),
                 'free_slots': sum(1 for day in week if not day['past'] for t in day['slots']
                                   if not any(i['at'][11:16] == t for i in day['items'])),
                 'next': {'title': nxt['title'], 'at': nxt['at']} if nxt else None,
                 'by_category': {}}
        for i in in_week:
            stats['by_category'][i.get('category') or 'other'] = stats['by_category'].get(i.get('category') or 'other', 0) + 1
        targets = [{'platform': a['platform'], 'name': a.get('remote_name') or a['name']} for a in self.app.pick_targets()]
        return {'week_start': first.isoformat(), 'today': today.isoformat(), 'days': week, 'queue': queue,
                'template': slots, 'stats': stats, 'targets': targets,
                'publish_langs': self.store.setting('publish_langs', ['ru'])}

    def publish_due(self, at=None):
        """Called by the scheduler: send planned posts whose time has come."""
        at = at or local_now()
        ready = getattr(self.app, 'network_ready', None)
        if ready and not ready():
            # Закрытый Mac просыпается «в темноте» раньше Wi-Fi: ждём сеть, план не трогаем.
            return
        self.resend_failed(at)
        try:
            self.publish_reels_due(at)
        except Exception:
            pass
        for m in self.picks():
            pick = m['pick']
            if m['status'] == 'approved' or not pick.get('plan_at') or pick.get('plan_missed'):
                continue
            when = parse_at(pick['plan_at'])
            if when > at:
                continue
            if at - when > LATE:
                pick = {**pick, 'plan_missed': True}
                try:
                    self.store.update_pick(m['id'], m['revision'], {'pick': pick})
                except Exception:
                    pass
                continue
            try:
                self.app.publish_pick(m['id'], m['revision'])
            except Exception:
                continue

    def resend_failed(self, at):
        """Повторить площадки, отказавшие до отправки, в течение LATE после публикации."""
        start = getattr(self.app, 'start_pick_delivery', None)
        if not start:
            return
        for m in self.picks():
            pick = m['pick']
            if m['status'] != 'approved':
                continue
            published = local_day(pick.get('published_at'))
            if not published or at - published > LATE:
                continue
            if not any(d.get('status') == 'failed' for d in (pick.get('deliveries') or {}).values()):
                continue
            tries, last = self._resends.get(m['id'], (0, None))
            if tries >= RESEND_TRIES or (last and at - last < RESEND_GAP) or self.store.active_job(m['id']):
                continue
            self._resends[m['id']] = (tries + 1, at)
            try:
                start(m['id'])
            except Exception:
                continue

    @staticmethod
    def _reel_delivery_error(reel):
        """Самая точная причина: ошибка первой площадки, иначе общий текст."""
        names = {'instagram': 'Instagram', 'facebook': 'Facebook', 'telegram': 'Telegram'}
        deliveries = reel.get('deliveries') or {}
        order = list(reel.get('platforms') or []) + [p for p in deliveries if p not in (reel.get('platforms') or [])]
        for p in order:
            d = deliveries.get(p) or {}
            if d.get('status') in ('failed', 'unknown') and d.get('error'):
                return f'{names.get(p, p)}: {d["error"]}'
        return 'Публикация ролика не завершилась — проверьте площадки и повторите вручную'

    def publish_reels_due(self, at):
        """Ролики по плану: отправка в срок; конфликт дня, устаревший сценарий и опоздание не уходят."""
        from .reels.store import ReelStore
        from .store import Conflict, now as stamp
        reels = self.reels()
        if not reels:
            return
        for reel in reels.store.all():
            kind, oid = reel['kind'], reel['owner_id']
            if reel.get('status') != 'planned' or not reel.get('plan_at'):
                continue
            try:
                fail = lambda text: reels.store.change(kind, oid, None, lambda r: r.update(status='failed', error=text))
                when = parse_at(reel['plan_at'])
                if when > at:
                    continue
                if reel.get('dispatched_at'):
                    # уже отправляли: заново не шлём; итог не пришёл — честный сбой, повтор вручную
                    if not self.store.active_job('reel:' + oid):
                        fail(self._reel_delivery_error(reel))
                    continue
                if at - when > LATE:
                    fail('Время публикации прошло')
                    continue
                reels.owner(kind, oid)
                if reels.is_stale(reel):
                    fail('Сценарий изменён — пересоберите ролик')
                    continue
                if (reel.get('built') or {}).get('voice') != 'neural':
                    fail('Сначала озвучьте ролик чисто')
                    continue
                if reel.get('check') or (reel.get('script') or {}).get('checked') is not True:
                    # подпись правится без пересборки, но с ошибками не уйдёт: ролик снят с плана, причина видна
                    reels._unplan(kind, oid, 'script', 'Исправьте ошибки в сценарии')
                    continue
                if reel.get('same_day_confirmed') != reel['plan_at'][:10] and self.reel_conflict(kind, oid, reel['plan_at']):
                    suggest = reels.suggest_for(kind, oid, at)
                    reels.store.change(kind, oid, None, lambda r: r.update(status='waiting_date', suggest_at=suggest))
                    continue
                if self.store.active_job('reel:' + oid):
                    continue
                platforms = reel.get('platforms') or reels.default_platforms()
                reels.store.change(kind, oid, None, lambda r: r.update(dispatched_at=stamp()))
                try:
                    reels.start_deliver(kind, oid, platforms)
                except Conflict:
                    reels.store.change(kind, oid, None, lambda r: r.pop('dispatched_at', None))
                except ValueError as e:
                    reels.store.change(kind, oid, None, lambda r: (r.pop('dispatched_at', None), r.update(status='failed', error=str(e))))
            except KeyError:
                continue
            except Exception:
                continue
