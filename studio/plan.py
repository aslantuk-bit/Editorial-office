"""Publication plan: a weekly calendar of pick posts, weekly time windows and due publishing."""
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Almaty')
DEFAULT_SLOTS = {'0': ['10:00'], '1': ['10:00'], '2': ['10:00'], '3': ['10:00'], '4': ['10:00']}
LATE = timedelta(hours=12)      # a plan missed by longer than this is not sent blindly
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
        return self.store.set_pick_plan(id, when.strftime('%Y-%m-%dT%H:%M'))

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
        week = []
        for d in days:
            key = d.isoformat()
            week.append({'date': key, 'weekday': d.weekday(), 'today': d == today, 'past': d < today,
                         'slots': slots.get(str(d.weekday()), []),
                         'items': sorted([i for i in items if i['at'][:10] == key], key=lambda i: i['at'])})
        in_week = [i for day in week for i in day['items']]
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
