"""Lossless second pass for numbered, timed sections of a single workout."""
import re


NUMBER = re.compile(r'^([1-9]|[Зз])[.)]\s+(.+)')
DAY = re.compile(
    r'^(?:#\s*)?((?:День\s+\d+|\d{2}\.\d{2}\.\d{4})(?:\s+·.*)?)$', re.I
)
TIME = re.compile(r'^(\d{1,2})\s*[-–—]\s*(\d{1,2})$')
INTERVAL = re.compile(
    r'^(первые|вторые|последние)\s+(\d+)\s+минут[ыа]?\s+(.+)', re.I
)


def numbered(text):
    groups = []
    heading = ''
    for raw in text.splitlines():
        line = raw.strip().rstrip(',;').strip()
        if not line:
            continue
        day = DAY.fullmatch(line)
        if day and not groups and not heading:
            heading = '# ' + day[1]
            continue
        if day or line.startswith(('#', '===')):
            return None
        match = NUMBER.match(line)
        if match:
            index = 3 if match[1].lower() == 'з' else int(match[1])
            if index != len(groups) + 1:
                return None
            groups.append([match[2]])
        elif groups:
            groups[-1].append(line)
        else:
            return None
    if len(groups) < 2 or not any(re.search(
            r'AMRAP|EMOM|таймер|каждые|интервал', " ".join(g), re.I)
            for g in groups):
        return None
    return heading, groups


def facts(text):
    text = text.lower().replace('ё', 'е')
    text = re.sub(r'(?<=\d)[.,](?=\d)', ':', text)
    text = re.sub(r'(?<=\d):00\b', '', text)
    return (tuple(int(s) for s in re.findall(r'\d+', text)),
            tuple(w for w in re.findall(r'[а-яa-z]+', text)
                  if w not in ('х', 'x')))


def render(group):
    first, *rest = group
    first = re.sub(r'(\d+)[хxХX×](?=\s|:|$)', r'\1×', first)
    first = re.sub(r'(\d+)\.(\d{2})(?=\s*мин)', r'\1:\2', first)
    out = ['## ' + first.rstrip(':')]
    # A trailing load explicitly scoped to part one belongs before its moves.
    timed = bool(re.search('таймер', first, re.I))
    if timed:
        notes = [line for line in rest if re.search(
            r'на первой части.*\d+\s*кг', line, re.I)]
        rest = [line for line in rest if line not in notes]
        for i, line in enumerate(rest):
            if re.match(r'^(AMRAP|EMOM)\b', line, re.I):
                rest[i + 1:i + 1] = notes
                break
        else:
            rest.extend(notes)
    for line in rest:
        line = re.sub(r'^[-•]\s*', '', line)
        period = TIME.fullmatch(line)
        interval = INTERVAL.fullmatch(line)
        if timed and period and int(period[1]) < int(period[2]):
            out.append(f'{period[1]}:00–{period[2]}:00:')
        elif interval:
            out += [f'{interval[1].capitalize()} {interval[2]} минут:',
                    '• ' + interval[3].lower()]
        elif re.fullmatch(r'\d+[хx×]:?', line, re.I):
            out.append(line.rstrip(':')[:-1] + ' раундов:')
        elif re.match(r'^(?:AMRAP|EMOM)\b', line, re.I):
            out.append(line.rstrip(':') + ':')
        elif re.match(r'^\d', line):
            out.append('• ' + line)
        else:
            out.append(line)
    return '\n'.join(out)


def recover(text, result, calendar):
    # The calendar prefixes an anchor, not an extra workout.
    anchor = re.match(r'^Опорная дата: (\d{2}\.\d{2}\.\d{4})\s*\n', text)
    parsed = numbered(text[anchor.end():] if anchor else text)
    if not parsed:
        return result
    heading, groups = parsed
    if not heading:
        headers = re.findall(r'(?m)^# [^\n]+', result)
        if len(headers) > 1:
            return result
        heading = '# День 1 · Тренировка'
        if (headers and DAY.fullmatch(headers[0])
                and calendar == bool(re.match(r'# \d{2}\.', headers[0]))):
            heading = headers[0]
        elif calendar:
            if not anchor:
                return result
            heading = '# ' + anchor[1]
    if calendar != bool(re.match(r'# \d{2}\.', heading)):
        return result
    sections = re.split(r'(?m)^##\s+', result)
    if (sections[0].strip() == heading and len(sections) == len(groups) + 1
            and all('• ' in s for s in sections[1:])
            and all(facts('\n'.join(g)) == facts(s)
                    for g, s in zip(groups, sections[1:]))):
        return result
    return heading + '\n' + '\n\n'.join(map(render, groups))
