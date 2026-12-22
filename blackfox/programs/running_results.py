"""Only explicit completed running segments count towards distance and pace."""
import re
from decimal import Decimal

RUN = re.compile(r'(?:бег|пробежка|run(?:ning)?)(?:\s*[:–-]\s*|\s+)', re.I)
PART = re.compile(
    r'(?:(\d{1,3})\s*[×хx*]\s*)?(\d{1,6}(?:[.,]\d{1,4})?)\s*'
    r'(км|km|м|m)(?:\s+(за|по)\s+'
    r'(\d{1,3}:[0-5]\d(?::[0-5]\d)?|\d{1,4}\s*мин(?:ут[ыа]?)?))?', re.I)
RUN_NAME = {'бег', 'пробежка', 'run', 'running', 'интервальный бег'}


def duration(text):
    if ':' not in text:
        return int(text.split('м')[0]) * 60
    seconds = 0
    for n in text.split(':'):
        seconds = seconds * 60 + int(n)
    return seconds


def running(entry, run, minutes):
    text = (entry.result or '').strip().lower()
    parts = re.split(r'\s*(?:[+;\n]|,(?!\d))\s*', text)
    lengths, times = [], []
    mixed = not run
    intervals = False
    for part in parts:
        prefix = RUN.match(part)
        if not prefix and not run:
            continue
        match = PART.fullmatch(part[prefix.end():] if prefix else part)
        if not match:
            mixed = mixed or bool(part)
            continue
        count, value, unit, mode, clock = match.groups()
        n = int(count or 1)
        meters = round(Decimal(value.replace(',', '.')) * n
                       * (1000 if unit in ('км', 'km') else 1))
        if not 0 < meters <= 1000000:
            mixed = True
            continue
        intervals |= count is not None
        lengths.append(meters)
        if clock:
            times.append(duration(clock) * (n if mode == 'по' else 1))

    # A structured log and its text summary may describe the same run.
    # Prefer the summary, never add the two sources together.
    recorded = [s['value'] for row in entry.exercises or []
                if row.get('unit') == 'м'
                and row['name'].strip().lower() in RUN_NAME
                for s in row['sets']]
    if not lengths and recorded:
        lengths = recorded
        intervals = True

    if not run and not lengths:
        return None, None
    seconds = None
    if times and len(times) == len(lengths) and min(times) > 0:
        seconds = sum(times)
    elif (not intervals and not mixed and not times and len(parts) == 1
          and not entry.exercises and minutes):
        seconds = minutes * 60
    return sum(lengths) or None, seconds
