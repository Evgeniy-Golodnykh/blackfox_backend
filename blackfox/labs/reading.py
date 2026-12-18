"""Reading a lab form. A PDF with text is read here, on our server, line
by line — it never leaves. A photo, a scan or a PDF without text goes to
the AI service, and only after the client agreed to it for this upload.
The file is never stored: we return the rows for the client to check."""

import base64
import io
import json
import logging
import re
from datetime import date

from .catalog import (
    MARKERS, convert, find_marker, norm_name, unit_token,
)
from .status import status

logger = logging.getLogger(__name__)

MAX_BYTES = 20 * 1024 * 1024
MAX_SIDE = 2000          # px, the longer side of a photo sent to the AI
MIN_ROWS = 3             # fewer from a PDF's text — it's a scan

LABS = [
    ('инвитро', 'Инвитро'), ('invitro', 'Инвитро'),
    ('гемотест', 'Гемотест'), ('gemotest', 'Гемотест'),
    ('kdl', 'KDL'), ('кдл', 'KDL'),
    ('хеликс', 'Хеликс'), ('helix', 'Хеликс'),
    ('cmd', 'CMD'), ('цмд', 'CMD'),
    ('ситилаб', 'Ситилаб'), ('citilab', 'Ситилаб'),
    ('lab4u', 'Lab4U'), ('labquest', 'LabQuest'), ('лабквест', 'LabQuest'),
    ('медси', 'Медси'), ('немолаб', 'Немолаб'), ('диалаб', 'Диалаб'),
    ('labcorp', 'Labcorp'), ('quest diagnostics', 'Quest'),
]
NUM = r'\d+(?:[.,]\d+)?'


class ReadError(ValueError):
    """The file can't be read; the message is for the client."""


class ConsentNeededError(Exception):
    """Only the AI can read this file, and the client hasn't agreed."""


def number(text):
    try:
        return float(text.replace(',', '.'))
    except (TypeError, ValueError, AttributeError):
        return None


def kind_of(upload):
    name = (getattr(upload, 'name', '') or '').lower()
    head = upload.read(5)
    upload.seek(0)
    if head.startswith(b'%PDF') or name.endswith('.pdf'):
        return 'pdf'
    return 'photo'


# ── A PDF's text ──

TABLE = re.compile(
    r'Наименование исследования\s+Результат'
    r'\s+Ед\. измерения\s+Норм\. значения',
    re.I)


def page_text(page):
    plain = page.extract_text() or ''
    if 'наименование исследования' in plain.lower():
        try:
            layout = page.extract_text(extraction_mode='layout')
            if TABLE.search(layout):
                return layout
        except (ValueError, KeyError, TypeError, IndexError,
                ZeroDivisionError):
            pass
    return plain


def pdf_text(data):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt('')
        return '\f'.join(page_text(page)
                         for page in reader.pages[:10])
    except (PdfReadError, ValueError, KeyError, TypeError) as error:
        raise ReadError('Не получилось открыть PDF.') from error


def find_lab(text):
    low = text.lower()
    for needle, name in LABS:
        if needle in low:
            return name
    return ''


def find_date(text):
    """The day blood was taken: a date on a «взятие / забор» line first;
    never a birth date."""

    found, other = [], []
    for line in text.splitlines():
        low = line.lower()
        if 'рожд' in low or 'birth' in low:
            continue
        for d, m, y in re.findall(r'\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b',
                                  line):
            try:
                day = date(int(y), int(m), int(d))
            except ValueError:
                continue
            if any(w in low for w in ('взят', 'забор', 'сдач', 'collect',
                                      'регистрац', 'поступ')):
                found.append(day)
            else:
                other.append(day)
    today = date.today()
    for day in found + other:
        if date(2000, 1, 1) <= day <= today:
            return day
    return None


def split_unit(rest):
    """The first unit in `rest` → (token, label, rest without it)."""

    words = rest.split()
    for i, word in enumerate(words):
        for size in (2, 1):
            chunk = ''.join(words[i:i + size])
            token = unit_token(chunk)
            if token:
                label = ' '.join(words[i:i + size])
                return token, label, ' '.join(words[:i] + words[i + size:])
    return '', '', rest


def find_ref(rest):
    text = re.sub('[—–−]', '-', rest)
    match = re.search(rf'({NUM})\s*-\s*({NUM})', text)
    if match:
        return number(match.group(1)), number(match.group(2))
    match = re.search(rf'(?:<=?|≤|до|менее|меньше|less than)\s*({NUM})',
                      text, re.I)
    if match:
        return None, number(match.group(1))
    match = re.search(rf'(?:>=?|≥|от|более|больше|greater than)\s*({NUM})',
                      text, re.I)
    if match:
        return number(match.group(1)), None
    return None, None


def alias_end(line):
    """(key, the line after the marker's name) when it starts with one."""

    text = norm_name(line)
    key = find_marker(text)
    if not key:
        return '', ''
    for alias in MARKERS[key]['aliases']:
        alias = norm_name(alias)
        if text.startswith(alias):
            return key, text[len(alias):]
    return key, ''


def row(key, name, value, token, label, low, high, sure=True, sign=''):
    """One row in the marker's own unit; unsure when the unit is unknown
    or the number is out of what's possible."""

    marker = MARKERS.get(key)
    if marker is None:
        return {'key': '', 'name': name[:120], 'value': value,
                'unit': label[:30], 'ref_low': low, 'ref_high': high,
                'sign': sign, 'status': status(value, low, high, sign),
                'sure': sure and bool(label)}
    raw = {'value': value, 'unit': label, 'ref_low': low, 'ref_high': high}
    converted = convert(key, value, token)
    if converted is None or (label and not token):
        converted, unit, sure = value, label or marker['label'], False
    else:
        unit = marker['label']
        low, high = convert(key, low, token), convert(key, high, token)
        if not token and marker['label']:
            sure = False
    lo, hi = marker['plaus']
    if not lo <= converted <= hi:
        sure = False
    return {'key': key, 'name': marker['name'], 'value': converted,
            'sign': sign, 'raw': raw if label else None,
            'unit': unit, 'ref_low': low,
            'ref_high': high,
            'status': status(converted, low, high, sign), 'sure': sure}


def clean_lines(text):
    """The text's lines with a name's «(…)» that runs onto the next line
    joined, the notes in brackets dropped and a unit stuck to the norm
    («мкМЕ/мл0,4») split."""

    raw = [line.strip() for line in text.splitlines() if line.strip()]
    lines, i = [], 0
    while i < len(raw):
        line = raw[i]
        while line.count('(') > line.count(')') and i + 1 < len(raw):
            i += 1
            line = line + raw[i]
        line = re.sub(r'\([^)]*\)', ' ', line)
        line = re.sub(r'([a-zа-яё%])(\d+[.,]\d)', r'\1 \2', line,
                      flags=re.I)
        lines.append(line)
        i += 1
    return lines


def table_key(name, label):
    text = norm_name(name)
    if '(mcv)' in name.lower():
        return 'mcv'
    if 'не-лпвп' in text or 'билирубин прямой' in text:
        return ''
    for phrase, key in [('высокой плотности', 'hdl'),
                        ('низкой плотности', 'ldl')]:
        if text.startswith('холестерин') and phrase in text:
            return key
    key = find_marker(name)
    if key in ('neut', 'lymph') and label != '%':
        return ''
    return key


def table_row(line, column):
    # A centered number must be in the result column, never in the
    # patient header, a footnote or the name (e.g. 25-OH vitamin D).
    parts = re.split(r'\s{2,}', line.strip(), maxsplit=2)
    if len(parts) != 3 or not re.match(r'[A-Za-zА-Яа-яЁё0-9]', parts[0]):
        return None
    name, raw, tail = parts
    match = re.fullmatch(rf'([<>≤≥]?)\s*({NUM})', raw)
    offset = line.find(raw, line.index(name) + len(name))
    if not match or abs(offset + len(raw) / 2 - column) > 6:
        return None
    return table_result(name, match, tail)


def table_result(name, match, tail):
    tail = re.sub(r'^[+–-]\s+', '', tail)
    fields = re.split(r'\s{2,}', tail, maxsplit=1)
    low, high = find_ref(fields[-1])
    only_ref = len(fields) == 1 and (low, high) != (None, None)
    label = '' if only_ref else fields[0]
    key = table_key(name, label)
    token = unit_token(label)
    result = row(key, name, number(match[2]), token, label, low, high,
                 sign=match[1])
    if key and token in MARKERS[key]['conv']:
        result['original'] = match[0] + ' ' + label
    return result


def table_rows(page):
    rows = []
    header = TABLE.search(page)
    if header:
        column = header.start() - page.rfind('\n', 0, header.start()) - 1
        column += header[0].lower().index('результат') + 4.5
        for line in page.splitlines():
            item = table_row(line, column)
            if item:
                rows.append(item)
    return rows


def parse_text(text):
    if not TABLE.search(text):
        return parse_lines(text)
    rows = []
    for page in text.split('\f'):
        table = table_rows(page)
        if table:
            rows.extend(table)
        elif not TABLE.search(page):
            rows.extend(parse_lines(page))
    return rows


def parse_lines(text):
    rows, seen = [], set()
    lines = clean_lines(text)
    for i, line in enumerate(lines):
        key, rest = alias_end(line)
        if not key or key in seen:
            continue
        if not re.search(NUM, rest) and i + 1 < len(lines):
            if not re.match(rf'^[<>≤≥]?\s*{NUM}(?:\s|$)', lines[i + 1]):
                continue
            rest = ' ' + norm_name(lines[i + 1])
        match = re.search(rf'([<>≤≥]?)\s*({NUM})', rest)
        if not match:
            continue
        value = number(match.group(2))
        after = rest[match.end():]
        token, label, after = split_unit(after)
        low, high = find_ref(after)
        seen.add(key)
        rows.append(row(key, line, value, token, label, low, high,
                        sign=match.group(1)))
    return rows


# ── The AI, for photos and scans ──

SYSTEM = """LABS. Ты читаешь бланк медицинского анализа крови.
Верни JSON: {"lab": "лаборатория или пусто", "taken": "YYYY-MM-DD — дата
взятия материала, не дата рождения, или пусто", "rows": [{"name":
"название как в бланке", "key": "ключ из списка ниже или пусто", "value":
число, "unit": "единица как в бланке", "ref_low": число или null,
"ref_high": число или null, "sure": true/false}]}.
Только показатели с числом. Норму бери ту, что напечатана в бланке; «< 5,2»
— ref_high 5.2. sure=false, если цифра читается неуверенно.
Не возвращай ФИО, дату рождения, номер заказа и другие личные данные.
Ключи: """


def keys_line():
    return '; '.join(f'{k} — {m["name"]}' for k, m in MARKERS.items())


def photo_part(data):
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        image = Image.open(io.BytesIO(data))
        image = ImageOps.exif_transpose(image).convert('RGB')
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise ReadError('Не получилось открыть фото — подойдёт JPEG, PNG '
                        'или PDF.') from error
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    image.save(out, 'JPEG', quality=85)
    url = 'data:image/jpeg;base64,' + base64.b64encode(out.getvalue()).decode()
    return {'type': 'image_url', 'image_url': {'url': url}}


def pdf_part(data):
    url = 'data:application/pdf;base64,' + base64.b64encode(data).decode()
    return {'type': 'file', 'file': {'filename': 'lab.pdf', 'file_data': url}}


def ask_ai(user, kind, data):
    from aicoach import coach, providers

    part = pdf_part(data) if kind == 'pdf' else photo_part(data)
    messages = [{'role': 'user', 'content': [
        {'type': 'text', 'text': 'Бланк анализа.'}, part]}]
    # Under gunicorn's 60 s per request, or the worker is killed mid-read.
    try:
        raw = coach.complete(user, 'labs', SYSTEM + keys_line(), messages,
                             None, max_tokens=6000, timeout=50)
    except providers.ProviderError as error:
        raise ReadError('Сейчас не получилось распознать — попробуйте '
                        'позже или загрузите PDF.') from error
    try:
        data = json.loads(re.search(r'\{.*\}', raw, re.S).group(0))
    except (AttributeError, ValueError) as error:
        raise ReadError('Не получилось распознать бланк.') from error
    return data


def from_ai(data):
    rows, seen = [], set()
    for item in (data.get('rows') or [])[:120]:
        if not isinstance(item, dict):
            continue
        value = item.get('value')
        value = number(str(value)) if value is not None else None
        name = str(item.get('name') or '').strip()
        if value is None or not name:
            continue
        key = str(item.get('key') or '')
        if key not in MARKERS:
            key = find_marker(name)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        unit = str(item.get('unit') or '')
        low = item.get('ref_low')
        high = item.get('ref_high')
        low = number(str(low)) if low is not None else None
        high = number(str(high)) if high is not None else None
        rows.append(row(key, name, value, unit_token(unit), unit, low, high,
                        sure=bool(item.get('sure', True))))
    taken = None
    try:
        taken = date.fromisoformat(str(data.get('taken') or ''))
    except ValueError:
        pass
    if taken and not date(2000, 1, 1) <= taken <= date.today():
        taken = None
    lab = str(data.get('lab') or '')[:60]
    return lab, taken, rows


def ai_ready():
    from aicoach import coach, providers

    return bool(providers.name()) and not coach.over_budget()


def read(user, upload, consent):
    """The form → {lab, taken, source, rows}. Raises ConsentNeededError
    when only the AI can read it and the client hasn't agreed, ReadError
    when it can't be read at all."""

    if upload.size > MAX_BYTES:
        raise ReadError('Файл больше 20 МБ.')
    kind = kind_of(upload)
    data = upload.read()
    if kind == 'pdf':
        text = pdf_text(data)
        rows = parse_text(text)
        if len(rows) >= MIN_ROWS or (rows and TABLE.search(text)):
            taken = find_date(text)
            return {'lab': find_lab(text), 'source': 'pdf', 'rows': rows,
                    'taken': taken.isoformat() if taken else None}
    if not ai_ready():
        raise ReadError('Фото и сканы сейчас не читаем — загрузите PDF из '
                        'лаборатории.')
    if not consent:
        raise ConsentNeededError()
    lab, taken, rows = from_ai(ask_ai(user, kind, data))
    if not rows:
        raise ReadError('Не нашли показателей — проверьте, что на фото '
                        'видна таблица с результатами.')
    return {'lab': lab, 'source': 'photo', 'rows': rows,
            'taken': taken.isoformat() if taken else None}
