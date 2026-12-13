import io
import zipfile
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from programs.tables import TableError, read_csv, read_google, read_xlsx
from programs.tests import User, make

MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
RELS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'


def xlsx(sheets):
    """A minimal .xlsx: {name: [[cell, …], …]}; strings shared, numbers
    inline — as Excel writes them."""

    shared = []
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as book:
        listed, rels = [], []
        for n, (name, rows) in enumerate(sheets.items(), start=1):
            xml_rows = []
            for r, row in enumerate(rows, start=1):
                cells = []
                for c, value in enumerate(row):
                    ref = f'{chr(65 + c)}{r}'
                    if value is None:
                        continue
                    if isinstance(value, str):
                        shared.append(value)
                        cells.append(f'<c r="{ref}" t="s"><v>'
                                     f'{len(shared) - 1}</v></c>')
                    else:
                        cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
            book.writestr(f'xl/worksheets/sheet{n}.xml',
                          f'<worksheet xmlns="{MAIN}"><sheetData>'
                          f'{"".join(xml_rows)}</sheetData></worksheet>')
            listed.append(f'<sheet name="{name}" sheetId="{n}" '
                          f'r:id="rId{n}"/>')
            rels.append(f'<Relationship Id="rId{n}" '
                        f'Target="worksheets/sheet{n}.xml"/>')
        book.writestr('xl/workbook.xml',
                      f'<workbook xmlns="{MAIN}" xmlns:r="{RELS}"><sheets>'
                      f'{"".join(listed)}</sheets></workbook>')
        book.writestr('xl/_rels/workbook.xml.rels',
                      '<Relationships>' + ''.join(rels) + '</Relationships>')
        book.writestr('xl/sharedStrings.xml',
                      f'<sst xmlns="{MAIN}">' + ''.join(
                          f'<si><t>{s}</t></si>' for s in shared) + '</sst>')
    return out.getvalue()


class ReadersTests(SimpleTestCase):

    def test_excel_sheets_rows_and_numbers(self):
        data = xlsx({
            'Неделя 1': [['День', 'Упражнение', 'Подходы', 'Вес'],
                         ['Пн', 'Присед', 5, 60.0],
                         [None, None, None, None],
                         ['Ср', 'Тяга', None, 82.5]],
            'Неделя 2': [['Пн', 'Жим', 3]],
        })
        self.assertEqual(read_xlsx(data),
                         '[Лист: Неделя 1]\n'
                         'День | Упражнение | Подходы | Вес\n'
                         'Пн | Присед | 5 | 60\n'
                         'Ср | Тяга |  | 82.5\n\n'
                         '[Лист: Неделя 2]\nПн | Жим | 3')

    def test_one_sheet_has_no_heading(self):
        self.assertEqual(read_xlsx(xlsx({'Лист1': [['Бег', '5 км']]})),
                         'Бег | 5 км')

    def test_csv_in_either_encoding_and_separator(self):
        text = 'День;Тренировка\nПн;Бег 5 км\n'
        self.assertEqual(read_csv(text.encode('cp1251')),
                         'День | Тренировка\nПн | Бег 5 км')
        self.assertEqual(read_csv('a,b\n1,2\n'.encode()), 'a | b\n1 | 2')

    def test_not_a_table(self):
        with self.assertRaises(TableError):
            read_xlsx(b'PK not really a zip')
        with self.assertRaises(TableError):
            read_xlsx(xlsx({'Пусто': [[None]]}))

    def test_google_link_is_rebuilt_not_fetched_as_given(self):
        sheet = '1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789'
        reply = mock.Mock(is_redirect=False, status_code=200,
                          headers={'Content-Type': 'application/vnd.openxml'})
        reply.iter_content.return_value = [xlsx({'Л': [['Бег']]})]
        with mock.patch('programs.tables.requests.Session') as session:
            session.return_value.get.return_value = reply
            text = read_google(f'https://docs.google.com/spreadsheets/d/'
                               f'{sheet}/edit#gid=0')
        self.assertEqual(text, 'Бег')
        url = session.return_value.get.call_args.args[0]
        self.assertEqual(url, f'https://docs.google.com/spreadsheets/d/'
                              f'{sheet}/export?format=xlsx')
        for bad in ('https://evil.example/spreadsheets/d/' + sheet,
                    'http://127.0.0.1/x', ''):
            with self.assertRaises(TableError):
                read_google(bad)

    def test_a_closed_google_sheet(self):
        sheet = '1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789'
        reply = mock.Mock(is_redirect=True, status_code=302, headers={
            'Location': 'https://accounts.google.com/ServiceLogin'})
        with mock.patch('programs.tables.requests.Session') as session:
            session.return_value.get.return_value = reply
            with self.assertRaisesMessage(TableError, 'Таблица закрыта'):
                read_google(f'https://docs.google.com/spreadsheets/d/{sheet}')


class ImportTableViewTests(APITestCase):

    def setUp(self):
        self.boss = make('boss')
        self.boss.role = User.Roles.ADMIN
        self.boss.save()
        self.url = '/api/admin/programs/hyrox/import/table/'

    def test_a_file_becomes_text(self):
        self.client.force_authenticate(self.boss)
        upload = SimpleUploadedFile('plan.xlsx', xlsx({'Л': [['Бег', 5]]}))
        response = self.client.post(self.url, {'file': upload},
                                    format='multipart')
        self.assertEqual(response.json(), {'text': 'Бег | 5'})
        response = self.client.post(self.url, {'url': 'nope'},
                                    format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('Google', response.json()['detail'])

    def test_only_the_programs_staff(self):
        self.client.force_authenticate(make('anna'))
        upload = SimpleUploadedFile('plan.csv', b'a,b\n')
        self.assertEqual(self.client.post(self.url, {'file': upload},
                                          format='multipart').status_code,
                         403)
