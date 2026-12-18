"""«Анализы»: saving a checked form, the overview with the ring, and one
marker's history with what it means."""

from datetime import date, timedelta

from django.db import transaction
from django.db.models import Avg
from django.utils import timezone

from .catalog import MARKERS, convert, group_name, unit_token
from .models import LabNudge, LabReport, LabResult
from .status import ref_text, status

ORDER = {'out': 0, 'edge': 1, 'ok': 2, 'none': 3}
MAX_ROWS = 150


class BadForm(ValueError):
    """The rows can't be saved; the message is for the client."""


def num(value):
    try:
        number = float(str(value).replace(',', '.'))
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) < 1e9 else None


def result_sign(item):
    sign = item.get('sign') or ''
    if sign not in ('', '<', '>', '≤', '≥'):
        raise BadForm('Проверьте знак перед результатом.')
    return sign


def other_key(name):
    return ('other:' + ' '.join(name.lower().split()))[:60]


@transaction.atomic
def save(user, data):
    try:
        taken = date.fromisoformat(str(data.get('taken') or ''))
    except ValueError as error:
        raise BadForm('Укажите дату сдачи анализа.') from error
    if not date(2000, 1, 1) <= taken <= timezone.localdate():
        raise BadForm('Дата сдачи — не позже сегодняшнего дня.')
    rows = data.get('rows') or []
    if not isinstance(rows, list) or not rows:
        raise BadForm('Нет ни одного показателя.')
    report = LabReport.objects.create(
        user=user, taken=taken, lab=str(data.get('lab') or '')[:60],
        source='photo' if data.get('source') == 'photo' else 'pdf')
    seen = set()
    for item in rows[:MAX_ROWS]:
        if not isinstance(item, dict):
            continue
        value = num(item.get('value'))
        name = str(item.get('name') or '').strip()[:120]
        key = str(item.get('key') or '')
        if key not in MARKERS:
            key = other_key(name) if name else ''
        if value is None or not key or key in seen:
            continue
        seen.add(key)
        marker = MARKERS.get(key)
        LabResult.objects.create(
            report=report, key=key, name=marker['name'] if marker else name,
            value=value, sign=result_sign(item),
            unit=str(item.get('unit') or (marker or {}).get('label', ''))[:30],
            ref_low=num(item.get('ref_low')) if item.get(
                'ref_low') is not None else None,
            ref_high=num(item.get('ref_high')) if item.get(
                'ref_high') is not None else None)
    if not seen:
        raise BadForm('Нет ни одного показателя с числом.')
    LabNudge.objects.filter(user=user, done_at__isnull=True).update(
        done_at=timezone.now())
    return report


def normalized(result, marker):
    # Store the reviewed numbers as printed. Normalize on read so that
    # older uploads benefit from the same mappings without a data rewrite.
    raw = {'value': result.value, 'unit': result.unit,
           'ref_low': result.ref_low, 'ref_high': result.ref_high}
    if not marker:
        return dict(raw, comparable=bool(result.unit))
    if result.unit == marker['label']:
        return dict(raw, comparable=True)
    token = unit_token(result.unit)
    if not token or convert(result.key, result.value, token) is None:
        return dict(raw, comparable=False)
    values = {k: convert(result.key, raw[k], token)
              for k in ('value', 'ref_low', 'ref_high')}
    return dict(values, unit=marker['label'], raw=raw, comparable=True)


def result_data(result):
    marker = MARKERS.get(result.key) or {}
    data = normalized(result, marker)
    return {
        'key': result.key, 'name': result.name,
        'group': marker.get('group', 'other'),
        'group_name': group_name(marker.get('group', '')),
        'short': marker.get('short', ''),
        **data, 'sign': result.sign,
        'ref': ref_text(data['ref_low'], data['ref_high']),
        'status': status(result.value, result.ref_low, result.ref_high,
                         result.sign),
        'taken': result.report.taken.isoformat(), 'lab': result.report.lab,
    }


def report_data(report, count=None):
    return {'id': report.id, 'lab': report.lab,
            'taken': report.taken.isoformat(), 'source': report.source,
            'count': report.results.count() if count is None else count}


def latest_by_key(user):
    """{key: [results, newest first]}."""

    by_key = {}
    for result in (LabResult.objects.select_related('report')
                   .filter(report__user=user)
                   .order_by('-report__taken', '-report_id', 'id')):
        by_key.setdefault(result.key, []).append(result)
    return by_key


def changed(before, after):
    if before['status'] != after['status']:
        return True
    base = abs(before['value']) or 1
    return abs(after['value'] - before['value']) / base >= 0.1


def previous_result(item, results):
    if item['sign'] or not item['comparable']:
        return None
    for result in results:
        before = result_data(result)
        if (before['comparable'] and not before['sign']
                and before['unit'] == item['unit']):
            return before
    return None


def change_number(point):
    if 'raw' in point and point['raw']['value'] != point['value']:
        return float(format(point['value'], '.4g'))
    return point['value']


def overview(user):
    by_key = latest_by_key(user)
    markers, changes = [], []
    counts = {'ok': 0, 'edge': 0, 'out': 0, 'none': 0}
    for results in by_key.values():
        item = result_data(results[0])
        before = previous_result(item, results[1:])
        item['previous'] = None
        if before is not None:
            item['previous'] = {'value': before['value'],
                                'taken': before['taken']}
            if changed(before, item):
                changes.append({
                    'key': item['key'], 'name': item['name'],
                    'before': change_number(before),
                    'after': change_number(item),
                    'unit': item['unit'], 'status': item['status']})
        counts[item['status']] += 1
        markers.append(item)
    markers.sort(key=lambda m: (ORDER[m['status']], m['name']))
    changes.sort(key=lambda c: ORDER[c['status']])
    reports = list(LabReport.objects.filter(user=user))
    counts_by_report = {r.id: r.results.count() for r in reports}
    return {
        'markers': markers, 'counts': counts, 'total': len(markers),
        'changes': changes[:5],
        'reports': [report_data(r, counts_by_report[r.id]) for r in reports],
        'latest': report_data(reports[0], counts_by_report[reports[0].id])
        if reports else None,
    }


# ── One marker ──

def diary_average(user, field, days=30):
    """The diary's average of `field` (and its target) over the days it
    was logged; (None, None) with fewer than a week of them."""

    from training.models import FoodDiary

    start = timezone.localdate() - timedelta(days=days)
    rows = FoodDiary.objects.filter(user=user, date__gte=start,
                                    **{f'{field}_actual__gt': 0})
    if rows.count() < 7:
        return None, None
    if field == 'sugar':
        return rows.aggregate(a=Avg('sugar_actual'))['a'], None
    data = rows.aggregate(actual=Avg(f'{field}_actual'),
                          target=Avg(f'{field}_target'))
    return data['actual'], data['target']


def sleep_average(user, days=14):
    from checkins.models import DailyCheckin

    start = timezone.localdate() - timedelta(days=days)
    rows = DailyCheckin.objects.filter(user=user, date__gte=start)
    if rows.count() < 5:
        return None
    return rows.aggregate(avg=Avg('sleep'))['avg']


def g(value):
    return f'{round(value):d} г'


def diary_line(user, topic):
    """One sentence tying the marker to the client's own diary, or ''."""

    if topic in ('fiber', 'protein'):
        actual, target = diary_average(user, topic)
        if actual is None or not target:
            return ''
        word = 'клетчатки' if topic == 'fiber' else 'белка'
        if actual < target * 0.9:
            return (f'По дневнику {word} в среднем {g(actual)} при цели '
                    f'{g(target)} — с этого стоит начать.')
        return (f'{word.capitalize()} по дневнику хватает: в среднем '
                f'{g(actual)} при цели {g(target)}.')
    if topic == 'sugar':
        actual, _ = diary_average(user, 'sugar')
        if actual is None:
            return ''
        tail = ' — его стоит сократить.' if actual > 50 else '.'
        return f'Сахара по дневнику в среднем {g(actual)} в день{tail}'
    if topic == 'sleep':
        avg = sleep_average(user)
        if avg is None or avg >= 3.5:
            return ''
        score = str(round(avg, 1)).replace('.', ',')
        return (f'Сон в чек-инах в среднем {score} из 5 — недосып тоже '
                'влияет на этот показатель.')
    return ''


def plural(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def hint(user, key, points):
    """The framed line: where the latest value is against the lab's norm,
    how many forms in a row, and the client's diary — or None."""

    if not points:
        return None
    last = points[-1]
    if last['status'] == 'none':
        return None
    marker = MARKERS.get(key) or {}
    high = last['ref_high'] is not None and (
        last['value'] > last['ref_high']
        or (last['ref_low'] is None)
        or last['value'] - last['ref_low'] > last['ref_high'] - last['value'])
    if last['status'] == 'ok':
        return 'В норме лаборатории.'
    streak = 0
    for point in reversed(points):
        if point['status'] != last['status']:
            break
        streak += 1
    side = 'Выше' if high else 'Ниже'
    if last['status'] == 'out':
        head = f'{side} нормы лаборатории'
    else:
        head = f'У {"верхней" if high else "нижней"} границы нормы лаборатории'
    if streak >= 2:
        head += f' {streak}-й анализ подряд'
    line = diary_line(user, marker.get('up' if high else 'down', ''))
    return f'{head}.' + (f' {line}' if line else '')


def marker_detail(user, key):
    results = [r for r in LabResult.objects.select_related('report')
               .filter(report__user=user, key=key)
               .order_by('report__taken', 'report_id')]
    if not results:
        return None
    points = [result_data(r) for r in results]
    marker = MARKERS.get(key) or {}
    last = points[-1]
    return {
        'key': key, 'name': last['name'], 'group': last['group'],
        'group_name': last['group_name'], 'short': marker.get('short', ''),
        'what': marker.get('what', ''), 'why': marker.get('why', ''),
        'link': marker.get('link', ''), 'unit': last['unit'],
        'latest': last, 'points': points, 'hint': hint(user, key, points),
    }
