"""Morning view of the same local-day plan."""
from datetime import timedelta

from django.utils import timezone

from course.progress import zone_of


def local_now(user):
    return timezone.now().astimezone(zone_of(user))


def night(user, today):
    from checkins.whoop_nights import night_days
    from programs.models import WhoopLink

    if not WhoopLink.objects.filter(user=user, member__isnull=False).exists():
        return {}, []
    rows = night_days(user, today - timedelta(days=30), today)
    current = rows.pop(today, {})
    baseline = []
    for key, name in [('minutes', 'сон, мин'), ('hrv', 'HRV, мс'),
                      ('recovery', 'восстановление, %'),
                      ('resting', 'пульс покоя')]:
        values = [v[key] for v in rows.values() if v.get(key) is not None]
        if current.get(key) is not None and len(values) >= 7:
            baseline.append(f'{name} {sum(values)/len(values):.1f} '
                            f'({len(values)} замеров)')
    return current, baseline


def night_metrics(current):
    metrics = []
    for key, label, unit in [('minutes', 'Сон', ''),
                             ('recovery', 'Восстановление', '%'),
                             ('hrv', 'HRV', ' мс'),
                             ('resting', 'Пульс покоя', ' уд/мин')]:
        value = current.get(key)
        if value is not None:
            text = (f'{value//60} ч {value%60:02d} мин' if key == 'minutes'
                    else f'{value:.0f}{unit}')
            metrics.append(dict(label=label, value=text))
    return metrics


def snapshot(user, today, brief):
    from aicoach.context import prefs_of
    from checkins.models import DailyCheckin

    prefs = prefs_of(user)
    sources = []
    current, baseline = night(user, today) if prefs.use_devices else ({}, [])
    metrics = night_metrics(current)
    if metrics:
        sources.append('WHOOP')
        brief['text'] += '\nСегодня утром WHOOP · ' + ' · '.join(
            item['label'] + ' ' + item['value'] for item in metrics)
    if baseline:
        brief['text'] += ('\nСредние за предыдущие 30 дней · '
                          + ', '.join(baseline))
    if prefs.use_diary:
        check = DailyCheckin.objects.filter(user=user, date=today).first()
        if check:
            sources.append('Чек-ин')
            for key, label in [('sleep', 'Оценка сна'),
                               ('wellbeing', 'Бодрость'),
                               ('stress', 'Стресс')]:
                score = getattr(check, key)
                if score is not None:
                    metrics.append(dict(label=label, value=f'{score}/5'))
    for line in brief['sources']:
        label = line.split(' · ')[0]
        if label not in sources and 'нет записей' not in line:
            sources.append(label)
    from aicoach.links import highlight
    insight = '' if brief.get('careful') else highlight(user, today)
    if insight:
        brief['text'] += ('\nОтдельная карточка, не повторяй вывод '
                          'и не делай причинных выводов. ' + insight)
    return dict(insight=insight, name=brief['name'] or '',
                date=today.isoformat(),
                metrics=metrics[:3], sources=sources)


def render(snapshot, raw, data, now):
    def phrase(key, limit):
        value = raw.get(key)
        return value.strip()[:limit] if isinstance(value, str) else ''

    steps = [v for v in data['todo'] if v.strip()][:2]
    summary = phrase('morning', 220) or data['workout'] or data['yesterday']
    if not summary or not steps:
        return None
    return dict(snapshot, summary=summary, steps=steps,
                why=phrase('reason', 240), time=now.strftime('%H:%M'))


def discussion(user, today):
    import json
    from aicoach.models import AiPlan

    kept = AiPlan.objects.filter(user=user, date=today).first()
    card = kept and kept.data.get('morning')
    if not card:
        return '\nСводка недоступна. Уточни, что клиент хочет обсудить.'
    return ('\nОбсуди эту сводку как предыдущий ответ: '
            + json.dumps(card, ensure_ascii=False))
