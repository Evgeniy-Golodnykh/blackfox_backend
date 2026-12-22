"""Compute editable spans locally. A model can only select an offered value."""
import json
import re

PROMPT = """
Ответ строго JSON {"points":[{"title":"…","text":"…"}],
"changes":[{"id":"…","value":"…","reason":"…","evidence":1}]}.
В options даны варианты для черновика. Меняй только при наличии
оснований в отчётах. evidence — номер фактически выполненной тренировки
из existing (поле ref). Укажи, что именно в этом отчёте подсказало
изменение. Не путай суммарную тяжесть занятия и RPE подхода. Сопоставляй
одинаковые упражнения, учитывай результат, RPE, отдых и объём. При
повторяющихся трудностях предложи облегчение, при стабильном выполнении
возможна небольшая прогрессия. Не повышай нагрузку при пропусках или
недостатке данных. Можно предложить разгрузку. До 6 изменений, одно
на строку. id из options, value строго строка из choices. reason — одно
понятное предложение до 160 знаков. Не придумывай вес. Если оснований
нет — changes: []. Не меняй расписание и упражнения.
"""

SETS = re.compile(
    r'(?<![\d.,:–-])(?P<sets>\d{1,2})\s*[×xх]\s*'
    r'(?P<reps>\d{1,3}(?:\s*[-–]\s*\d{1,3})?)(?![\d:.,]\d|\d)', re.I)
LOAD = re.compile(
    r'(?<![\d.,:–-])(?P<kg>\d{1,3}(?:[.,]\d{1,2})?)\s*кг\b|'
    r'(?:RPE|ИВН)\s*[:=]?\s*(?P<rpe>\d{1,2}(?:\s*[-–]\s*\d{1,2})?)'
    r'(?![\d.,]\d|\d)|'
    r'отдых\s*[:–-]?\s*(?P<rest>\d{1,3})\s*(?:с|сек\w*)\b', re.I)


def choices(kind, number):
    bounds = re.split(r'\s*[-–]\s*', number)
    if len(bounds) == 2:
        return bounds if 0 < int(bounds[0]) < int(bounds[1]) <= (
            10 if kind == 'rpe' else 30) else []
    value = float(number.replace(',', '.'))
    step, cap = {'kg': (2.5, 400), 'sets': (1, 12), 'reps': (1, 30),
                 'rest': (15, 300), 'rpe': (1, 10)}[kind]
    if value > cap or not value or (kind == 'kg' and value < 25):
        return []
    return [f'{v:g}'.replace('.', ',') for v in (value - step, value + step)
            if 0 < v <= cap]


def spans(line):
    if '://' in line or line.startswith(('#', '//', '===')):
        return
    sets = list(SETS.finditer(line))
    if len(sets) > 1:
        return
    if sets:
        match = sets[0]
        yield 'sets', match
        if not re.match(r'\s*(?:кг|км|м|сек|с\b|%|×|x|х)',
                        line[match.end():], re.I):
            yield 'reps', match
    for match in LOAD.finditer(line):
        yield match.lastgroup, match


def options(days):
    result = {}
    for day in days:
        exercise = ''
        for i, raw in enumerate(day['plan'].split('\n')):
            line = raw.strip()
            if line.startswith('#'):
                exercise = ''
            if SETS.search(line):
                exercise = line
            for kind, match in spans(line):
                values = choices(kind, match[kind])
                if not values or len(line) > 220:
                    continue
                key = f"{day['day']}.{i}.{match.start(kind)}"
                result[key] = dict(
                    day=day['day'], line=i, before=line, field=kind,
                    exercise=exercise if exercise != line else '',
                    choices=values, start=match.start(kind),
                    end=match.end(kind))
                if len(result) >= 120:
                    return result
    return result


def context(data):
    refs = [row for row in data['existing'] if row.get('done')
            and row.get('date') and row['day'] < data['start_day']]
    for i, row in enumerate(refs, 1):
        row['ref'] = i
    spans_by_id = options(data['proposed']) if refs else {}
    data['options'] = [
        dict(id=k, day=v['day'], line=v['line'] + 1,
             field=v['field'], choices=v['choices'])
        for k, v in spans_by_id.items()]
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'))


def changes(content, raw):
    if not isinstance(raw, list) or not raw:
        return []
    data = json.loads(content)
    candidates = options(data['proposed'])
    refs = {row['ref']: row for row in data['existing'] if 'ref' in row}
    result, seen = [], set()
    for item in raw[:20]:
        if not isinstance(item, dict):
            continue
        choice = candidates.get(str(item.get('id')))
        value, reason = item.get('value'), item.get('reason')
        ref = item.get('evidence')
        if not (choice and value in choice['choices']
                and type(ref) is int and ref in refs
                and isinstance(reason, str) and reason.strip()):
            continue
        day, line = choice['day'], choice['line']
        if (day, line) in seen:
            continue
        seen.add((day, line))
        before = choice['before']
        after = before[:choice['start']] + value + before[choice['end']:]
        result.append(dict(day=day, line=line, before=before, after=after,
                           reason=reason.strip()[:160],
                           exercise=choice['exercise'],
                           date=refs[ref]['date'],
                           title=refs[ref].get('title', '')))
        if len(result) == 6:
            break
    return result
