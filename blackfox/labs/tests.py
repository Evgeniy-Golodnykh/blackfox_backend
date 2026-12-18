from datetime import date, timedelta
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from coaching.models import CoachClient
from users.models import User

from .catalog import find_marker, unit_token
from .models import LabNudge, LabReport
from .reading import find_date, parse_text
from .status import status

FORM = '''ИНВИТРО  Дата рождения: 01.02.1985
Дата взятия образца: 08.12.2026
Холестерин общий 6,7 ммоль/л < 5,2
Холестерин ЛПНП 4,2 ммоль/л < 3,0
Глюкоза 84 mg/dL 65 - 99
Ферритин 38 мкг/л 30 - 400
Тестостерон
548 ng/dL 264 - 916
'''


def make(name, role=User.Roles.USER, **extra):
    return User.objects.create_user(username=name,
                                    email=f'{name}@example.com',
                                    password='x', gender='female',
                                    role=role, **extra)


def pdf():
    return SimpleUploadedFile('form.pdf', b'%PDF-1.4 x',
                              content_type='application/pdf')


def photo():
    return SimpleUploadedFile('form.jpg', b'\xff\xd8\xff photo',
                              content_type='image/jpeg')


ROWS = [
    {'key': 'ldl', 'name': 'ЛПНП', 'value': 4.2, 'unit': 'ммоль/л',
     'ref_low': None, 'ref_high': 3.0},
    {'key': 'ferritin', 'name': 'Ферритин', 'value': 38, 'unit': 'мкг/л',
     'ref_low': 30, 'ref_high': 400},
    {'key': 'glucose', 'name': 'Глюкоза', 'value': 4.7, 'unit': 'ммоль/л',
     'ref_low': 3.9, 'ref_high': 5.6},
    {'key': '', 'name': 'Something new', 'value': 2, 'unit': 'x',
     'ref_low': None, 'ref_high': None},
]


class ReadingTests(TestCase):

    def test_catalog_units_status(self):
        self.assertEqual(find_marker('Холестерин ЛПНП (прямой)'), 'ldl')
        self.assertEqual(find_marker('Холестерин общий'), 'chol')
        self.assertEqual(find_marker('Hb A1c'), 'hba1c')
        self.assertEqual(unit_token('µmol/L'), 'umol/l')
        self.assertEqual(unit_token('x10^9/л'), 'e9/l')
        self.assertEqual(status(6.7, None, 5.2), 'out')
        self.assertEqual(status(38, 30, 400), 'edge')
        self.assertEqual(status(4.7, 3.9, 5.6), 'ok')
        self.assertEqual(status(2, None, None), 'none')

    def test_parse_text_converts_and_finds_the_day(self):
        rows = {r['key']: r for r in parse_text(FORM)}
        self.assertEqual(rows['chol']['ref_high'], 5.2)
        self.assertEqual(rows['chol']['status'], 'out')
        self.assertAlmostEqual(rows['glucose']['value'], 4.66, places=2)
        self.assertEqual(rows['glucose']['unit'], 'ммоль/л')
        self.assertAlmostEqual(rows['testo']['value'], 19.0, places=1)
        self.assertEqual(find_date(FORM), date(2026, 12, 8))


class ApiTests(TestCase):

    def setUp(self):
        self.anna = make('anna')
        self.coach = make('fox', User.Roles.COACH)
        self.other = make('wolf', User.Roles.COACH)
        CoachClient.objects.create(client=self.anna, coach=self.coach)
        self.api = APIClient()
        self.api.force_authenticate(self.anna)

    @mock.patch('labs.reading.pdf_text', return_value=FORM)
    def test_pdf_is_read_here_and_nothing_is_kept(self, _):
        data = self.api.post('/api/labs/read/', {'file': pdf()},
                             format='multipart').json()
        self.assertEqual(data['source'], 'pdf')
        self.assertEqual(data['lab'], 'Инвитро')
        self.assertEqual(data['taken'], '2026-12-08')
        self.assertEqual(len(data['rows']), 5)
        self.assertEqual(LabReport.objects.count(), 0)

    @mock.patch('labs.reading.pdf_text', return_value='скан без текста')
    def test_scan_and_photo_need_consent(self, _):
        response = self.api.post('/api/labs/read/', {'file': pdf()},
                                 format='multipart')
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()['needs_consent'])
        response = self.api.post('/api/labs/read/', {'file': photo()},
                                 format='multipart')
        self.assertEqual(response.status_code, 409)

    @mock.patch('labs.reading.photo_part',
                return_value={'type': 'text', 'text': ''})
    def test_photo_with_consent_goes_to_the_ai(self, _):
        data = self.api.post('/api/labs/read/',
                             {'file': photo(), 'consent': '1'},
                             format='multipart').json()
        self.assertEqual(data['source'], 'photo')
        rows = {r['key']: r for r in data['rows']}
        self.assertFalse(rows['creatinine']['sure'])
        self.assertEqual(rows['ldl']['status'], 'out')

    def save(self, taken, rows=ROWS):
        response = self.api.post('/api/labs/', {
            'taken': taken, 'lab': 'Инвитро', 'source': 'pdf',
            'rows': rows}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def test_harmonized_history(self):
        self.save('2023-02-01', [ROWS[2]])
        parsed = parse_text('Глюкоза 90 mg/dL 70 - 100')[0]
        self.assertEqual(parsed['raw']['value'], 90)
        source = dict(parsed, **parsed['raw'])
        self.save('2024-01-01', [source])
        data = self.api.get('/api/labs/markers/glucose/').json()
        first, second = data['points']
        self.assertEqual(first['ref_low'], 3.9)
        self.assertEqual(second['unit'], first['unit'])
        self.assertAlmostEqual(second['value'], 90 / 18.016)
        self.assertAlmostEqual(second['ref_low'], 70 / 18.016)
        self.assertAlmostEqual(second['ref_high'], 100 / 18.016)
        self.assertEqual(second['raw'], parsed['raw'])
        data = self.save('2025-01-01', [dict(ROWS[2], value=5.1)])
        previous = data['markers'][0]['previous']
        self.assertAlmostEqual(previous['value'], second['value'])
        data = self.save('2025-02-01', [dict(ROWS[2], unit='unknown')])
        self.assertFalse(data['markers'][0]['comparable'])
        self.assertIsNone(data['markers'][0]['previous'])

    def test_save_overview_history_and_hint(self):
        from training.models import FoodDiary

        self.save('2026-06-01', [dict(ROWS[0], value=3.6),
                                 dict(ROWS[1], value=52)])
        data = self.save('2026-12-08')
        self.assertEqual(data['total'], 4)
        self.assertEqual(data['counts'],
                         {'ok': 1, 'edge': 1, 'out': 1, 'none': 1})
        self.assertEqual(data['markers'][0]['key'], 'ldl')
        self.assertEqual(data['markers'][0]['previous']['value'], 3.6)
        self.assertEqual([c['key'] for c in data['changes']],
                         ['ldl', 'ferritin'])
        self.assertEqual(data['latest']['count'], 4)
        today = timezone.localdate()
        for n in range(10):
            FoodDiary.objects.create(user=self.anna,
                                     date=today - timedelta(days=n),
                                     fiber_actual=14, fiber_target=25)
        detail = self.api.get('/api/labs/markers/ldl/').json()
        self.assertEqual([p['value'] for p in detail['points']], [3.6, 4.2])
        self.assertIn('Выше нормы лаборатории 2-й анализ подряд',
                      detail['hint'])
        self.assertIn('клетчатки в среднем 14 г при цели 25 г',
                      detail['hint'])
        self.assertTrue(detail['what'])

    def test_who_sees_whose(self):
        self.save('2026-12-08')
        self.api.force_authenticate(self.coach)
        data = self.api.get('/api/labs/', {'user': 'anna'}).json()
        self.assertEqual(data['total'], 4)
        self.assertTrue(data['can_ask'])
        self.assertFalse(data['own'])
        self.api.force_authenticate(self.other)
        self.assertEqual(self.api.get('/api/labs/', {'user': 'anna'})
                         .status_code, 404)
        self.assertEqual(self.api.get('/api/labs/markers/ldl/',
                                      {'user': 'anna'}).status_code, 404)

    def test_delete(self):
        report = self.save('2026-12-08')['saved']
        self.api.force_authenticate(self.coach)
        self.assertEqual(self.api.delete(f'/api/labs/{report}/')
                         .status_code, 404)
        self.api.force_authenticate(self.anna)
        self.assertEqual(self.api.delete(f'/api/labs/{report}/')
                         .json()['total'], 0)


class NudgeTests(TestCase):

    def setUp(self):
        self.anna = make('anna')
        self.coach = make('fox', User.Roles.COACH, first_name='Анна')
        CoachClient.objects.create(client=self.anna, coach=self.coach)
        self.api = APIClient()
        self.api.force_authenticate(self.anna)

    def card(self):
        return self.api.get('/api/labs/nudge/').json()['card']

    def age(self, days):
        self.anna.date_joined = timezone.now() - timedelta(days=days)
        self.anna.save(update_fields=['date_joined'])

    def test_intro_after_a_week_then_a_pause(self):
        self.age(3)
        self.assertIsNone(self.card())
        self.age(8)
        card = self.card()
        self.assertEqual(card['kind'], 'intro')
        self.assertEqual(self.card()['id'], card['id'])
        self.api.post('/api/labs/nudge/', {'id': card['id']}, format='json')
        self.assertIsNone(self.card())

    def test_coach_ask_shows_and_a_form_closes_it(self):
        self.api.force_authenticate(self.coach)
        with mock.patch('programs.personal.send_in_background') as send:
            self.assertEqual(self.api.post(
                '/api/labs/ask/', {'user': 'anna', 'note': 'Нужен ферритин'},
                format='json').status_code, 200)
        self.assertEqual(send.call_args[0][0], self.anna)
        self.api.force_authenticate(self.anna)
        card = self.card()
        self.assertEqual(card['kind'], 'coach')
        self.assertEqual(card['text'], 'Нужен ферритин')
        self.api.post('/api/labs/', {'taken': '2026-12-08', 'rows': ROWS},
                      format='json')
        self.assertTrue(LabNudge.objects.get(kind='coach').done_at)
        self.assertIsNone(self.card())

    def test_a_stranger_cant_ask(self):
        stranger = make('wolf', User.Roles.COACH)
        self.api.force_authenticate(stranger)
        self.assertEqual(self.api.post('/api/labs/ask/', {'user': 'anna'},
                                       format='json').status_code, 404)

    def test_retest_after_half_a_year(self):
        self.age(400)
        taken = (timezone.localdate() - timedelta(days=200)).isoformat()
        self.api.post('/api/labs/', {'taken': taken, 'rows': ROWS},
                      format='json')
        card = self.card()
        self.assertEqual(card['kind'], 'retest')
        self.assertEqual([i['name'] for i in card['items']],
                         ['ЛПНП', 'Ферритин'])


class TableTests(TestCase):
    def test_columns_and_qualifier(self):
        text = (
            'Наименование исследования   Результат   Ед. измерения   '
            'Норм. значения\n'
            'Глюкоза                        5.18       ммоль/л       4–6\n'
            'Липопротеин (а)                <3.00      мг/дл         <30\n'
            'Лимфоциты                      2.45       10*9/л        1-3\n'
            'Лимфоциты %                    40.3       %             12-47\n'
            '                            1-2 года      10-20\n'
        )
        rows = parse_text(text)
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]['ref_high'], 6)
        self.assertEqual(rows[1]['sign'], '<')
        self.assertEqual(rows[1]['ref_high'], 30)
        self.assertNotEqual(rows[2]['key'], rows[3]['key'])

    def test_no_borrowed_numbers(self):
        rows = parse_text('Глюкоза\n№ направления: 123456\n'
                          'ГГТ\n25-OH витамин D 35 нг/мл\n'
                          'ТТГ 1.1163 мкМЕ/мл 0.35−4.94')
        self.assertEqual([r['key'] for r in rows], ['vitd', 'tsh'])
        self.assertEqual(rows[-1]['value'], 1.1163)
        self.assertEqual(rows[-1]['ref_high'], 4.94)

    def test_limit_round_trip(self):
        client = APIClient()
        client.force_authenticate(make('lab_limits'))
        item = {'name': 'Показатель', 'sign': '<', 'value': 3,
                'ref_high': 30, 'unit': 'мг/дл'}
        response = client.post('/api/labs/', {
            'taken': timezone.localdate().isoformat(), 'rows': [item],
        }, format='json')
        self.assertEqual(response.status_code, 201)
        marker = response.json()['markers'][0]
        self.assertEqual(marker['sign'], '<')
        self.assertEqual(marker['value'], 3)
        self.assertEqual(marker['status'], 'none')
