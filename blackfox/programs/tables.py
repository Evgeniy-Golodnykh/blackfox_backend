"""A coach's program as a spreadsheet — an Excel file, a CSV or a Google
Sheets link — turned into plain text: each sheet under its name, each row
a line of its cells separated by « | ». The app puts the text in the
import field, and Фокс rewrites it into the template. Nothing is saved.

Excel is read with the standard library (an .xlsx is a zip of XML), with
limits on the file, the unpacked size and the cells, so a hostile file
can't eat the server."""

import csv
import io
import re
import zipfile
from xml.etree import ElementTree

import requests

MAX_FILE = 5 * 1024 * 1024
MAX_UNPACKED = 40 * 1024 * 1024
MAX_ROWS = 3000
MAX_COLUMNS = 40
MAX_TEXT = 120_000
TIMEOUT = 15

NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
REL_NS = ('{http://schemas.openxmlformats.org/officeDocument/2006/'
          'relationships}id')
SHEETS_URL = re.compile(
    r'^https://docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]{20,})')
# Where Google may send the export (it redirects to its file servers).
GOOGLE_HOSTS = ('docs.google.com', '.googleusercontent.com')

bad_file_message = ('Не получилось прочитать таблицу. Сохраните её как '
                    '.xlsx или .csv и загрузите ещё раз.')
too_big_message = 'Файл больше 5 МБ — разделите программу на части.'
bad_link_message = ('Это не ссылка на Google Таблицу. Скопируйте ссылку '
                    'из адресной строки таблицы.')
closed_link_message = ('Таблица закрыта. В Google Таблицах нажмите '
                       '«Настройки доступа» → «Все, у кого есть ссылка» '
                       '→ «Читатель» и загрузите ещё раз.')
unreachable_message = 'Google не ответил. Попробуйте ещё раз через минуту.'
empty_message = 'В таблице нет текста.'


class TableError(Exception):
    """A message for the coach."""


def clean(value):
    return ' '.join(str(value).split())


def as_text(sheets):
    """[(name, rows)] → the text the import field gets."""

    parts = []
    named = len(sheets) > 1
    for name, rows in sheets:
        lines = []
        for row in rows[:MAX_ROWS]:
            cells = [clean(c) for c in row[:MAX_COLUMNS]]
            while cells and not cells[-1]:
                cells.pop()
            if any(cells):
                lines.append(' | '.join(cells))
        if not lines:
            continue
        parts.append((f'[Лист: {name}]\n' if named else '')
                     + '\n'.join(lines))
    text = '\n\n'.join(parts).strip()
    if not text:
        raise TableError(empty_message)
    return text[:MAX_TEXT]


def column_index(ref):
    """'C12' → 2."""

    letters = re.match(r'[A-Z]+', ref or '')
    if not letters:
        return None
    index = 0
    for char in letters.group(0):
        index = index * 26 + ord(char) - 64
    return index - 1


def read_xlsx(data):
    try:
        book = zipfile.ZipFile(io.BytesIO(data))
        if sum(i.file_size for i in book.infolist()) > MAX_UNPACKED:
            raise TableError(too_big_message)
        names = set(book.namelist())

        shared = []
        if 'xl/sharedStrings.xml' in names:
            root = ElementTree.fromstring(book.read('xl/sharedStrings.xml'))
            for item in root.findall('m:si', NS):
                shared.append(''.join(t.text or '' for t in item.iter(
                    f'{{{NS["m"]}}}t')))

        workbook = ElementTree.fromstring(book.read('xl/workbook.xml'))
        rels = ElementTree.fromstring(
            book.read('xl/_rels/workbook.xml.rels'))
        targets = {r.get('Id'): r.get('Target') for r in rels}
        sheets = []
        for sheet in workbook.findall('m:sheets/m:sheet', NS):
            target = targets.get(sheet.get(REL_NS), '')
            if target.startswith('/'):
                path = target.lstrip('/')
            else:
                path = f'xl/{target}'
            if path not in names:
                continue
            sheets.append((sheet.get('name') or 'Лист',
                           sheet_rows(book.read(path), shared)))
    except TableError:
        raise
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError,
            ValueError):
        raise TableError(bad_file_message)
    return as_text(sheets)


def sheet_rows(xml, shared):
    root = ElementTree.fromstring(xml)
    rows = []
    for row in root.iterfind('m:sheetData/m:row', NS):
        if len(rows) >= MAX_ROWS:
            break
        cells = []
        for cell in row.findall('m:c', NS):
            index = column_index(cell.get('r'))
            if index is None:
                index = len(cells)
            if index >= MAX_COLUMNS:
                continue
            kind = cell.get('t')
            if kind == 'inlineStr':
                value = ''.join(t.text or '' for t in cell.iter(
                    f'{{{NS["m"]}}}t'))
            else:
                raw = cell.findtext('m:v', default='', namespaces=NS)
                if kind == 's' and raw.isdigit() and int(raw) < len(shared):
                    value = shared[int(raw)]
                else:
                    value = number(raw)
            while len(cells) < index:
                cells.append('')
            cells.append(value)
        rows.append(cells)
    return rows


def number(raw):
    """'60.0' → '60'; anything else as it is."""

    try:
        value = float(raw)
    except ValueError:
        return raw
    return str(int(value)) if value.is_integer() else raw


def read_csv(data):
    for encoding in ('utf-8-sig', 'cp1251'):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise TableError(bad_file_message)
    try:
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=',;\t')
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))[:MAX_ROWS]
    return as_text([('Лист', rows)])


def read_file(name, data):
    if len(data) > MAX_FILE:
        raise TableError(too_big_message)
    lower = (name or '').lower()
    if lower.endswith('.xlsx') or data[:2] == b'PK':
        return read_xlsx(data)
    if lower.endswith(('.csv', '.tsv', '.txt')):
        return read_csv(data)
    raise TableError(bad_file_message)


def google_host(url):
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or '').lower()
    return host == GOOGLE_HOSTS[0] or host.endswith(GOOGLE_HOSTS[1])


def read_google(link):
    """A Google Sheets link (shared «Все, у кого есть ссылка») → text. The
    address is built here from the sheet's id — never fetched as given."""

    found = SHEETS_URL.match(str(link or '').strip())
    if not found:
        raise TableError(bad_link_message)
    url = (f'https://docs.google.com/spreadsheets/d/{found.group(1)}'
           '/export?format=xlsx')
    try:
        response = follow(url)
        kind = response.headers.get('Content-Type', '')
        if response.status_code in (401, 403, 404) or 'html' in kind:
            raise TableError(closed_link_message)
        if response.status_code != 200:
            raise TableError(unreachable_message)
        data = b''
        for chunk in response.iter_content(64 * 1024):
            data += chunk
            if len(data) > MAX_FILE:
                raise TableError(too_big_message)
    except requests.RequestException:
        raise TableError(unreachable_message)
    return read_xlsx(data)


def follow(url):
    """GET, following Google's redirects only while they stay on Google's
    hosts; a closed sheet is sent to the sign-in page."""

    session = requests.Session()
    for _ in range(5):
        response = session.get(url, timeout=TIMEOUT, stream=True,
                               allow_redirects=False)
        if not response.is_redirect:
            return response
        url = response.headers.get('Location', '')
        if not google_host(url):
            raise TableError(closed_link_message)
    raise TableError(unreachable_message)


def table_view(draft=False):
    """The view class, built here so the module stays importable without
    the REST framework in the readers' tests."""

    from rest_framework import status
    from rest_framework.permissions import IsAuthenticated
    from rest_framework.response import Response
    from rest_framework.views import APIView

    from api.permissions import IsAdminOrCoach
    from programs.admin_api import CanManageProgram

    class ImportTableView(APIView):
        """POST /api/admin/programs/<slug>/import/table/ — a file (.xlsx,
        .csv) or {"url": a Google Sheets link} → {"text"}: the table as
        text for the import field. Nothing is saved."""

        permission_classes = (IsAuthenticated,
                              IsAdminOrCoach if draft else CanManageProgram)

        def post(self, request, slug=None):
            upload = request.FILES.get('file')
            try:
                if upload is not None:
                    if upload.size > MAX_FILE:
                        raise TableError(too_big_message)
                    text = read_file(upload.name, upload.read())
                else:
                    text = read_google(request.data.get('url'))
            except TableError as err:
                return Response({'detail': str(err)},
                                status=status.HTTP_400_BAD_REQUEST)
            return Response({'text': text})

    return ImportTableView
