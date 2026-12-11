from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from recap.periods import is_open, latest, period_of, title
from recap.stats import top_share

User = get_user_model()
TODAY = date(2026, 12, 9)


class PeriodTests(SimpleTestCase):

    def test_calendar_periods(self):
        self.assertEqual(period_of('month', date(2026, 11, 1)),
                         (date(2026, 11, 1), date(2026, 11, 30)))
        self.assertEqual(period_of('quarter', date(2026, 7, 1)),
                         (date(2026, 7, 1), date(2026, 9, 30)))
        self.assertEqual(period_of('half', date(2026, 7, 1)),
                         (date(2026, 7, 1), date(2026, 12, 31)))
        self.assertIsNone(period_of('quarter', date(2026, 8, 1)))
        self.assertIsNone(period_of('month', date(2026, 11, 2)))
        self.assertIsNone(period_of('week', date(2026, 11, 2)))
        self.assertEqual(title('month', date(2026, 11, 1)), 'Ноябрь 2026')
        self.assertEqual(title('quarter', date(2026, 7, 1)),
                         '3 квартал 2026')
        self.assertEqual(title('half', date(2026, 1, 1)),
                         '1 полугодие 2026')
        self.assertEqual(title('year', date(2026, 1, 1)), '2026')

    def test_the_newest_over_and_the_year_from_15_december(self):
        self.assertEqual(latest(TODAY), [
            ('month', date(2026, 11, 1)), ('quarter', date(2026, 7, 1)),
            ('half', date(2026, 1, 1)), ('year', date(2025, 1, 1)),
        ])
        self.assertEqual(latest(date(2026, 12, 15))[3],
                         ('year', date(2026, 1, 1)))
        self.assertFalse(is_open('month', date(2026, 12, 1), TODAY))

    def test_top_share_needs_enough_clients(self):
        self.assertIsNone(top_share(10, [5] * 20))
        self.assertEqual(top_share(10, [5] * 27 + [10, 12, 30]), 10)
        self.assertEqual(top_share(40, [5] * 29 + [40]), 4)
        self.assertIsNone(top_share(0, [5] * 40))


@mock.patch('recap.views.timezone.localdate', return_value=TODAY)
class RecapApiTests(TestCase):

    def setUp(self):
        from tgbot.tests_notifications import make_client

        self.user = make_client('anna')
        self.user.first_name = 'Аня'
        self.user.save()
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def november(self):
        """20 days: 12 in the norm, one over, 7 in the norm; weight
        from 80 down to 78.1."""

        from tgbot.tests_notifications import eat
        for n in range(1, 21):
            over = n == 13
            eat(self.user, date(2026, 11, n),
                calories=2300 if over else 1900,
                weight=round(80 - (n - 1) * 0.1, 1))

    def test_a_month_with_its_numbers(self, _):
        self.november()
        listing = self.api.get('/api/recaps/').json()
        self.assertEqual(listing, [{'kind': 'month', 'start': '2026-11-01',
                                    'title': 'Ноябрь 2026'}])
        data = self.api.get('/api/recaps/month/2026-11-01/').json()
        self.assertEqual(data['title'], 'Ноябрь 2026')
        self.assertEqual(data['name'], 'Аня')
        self.assertEqual(data['days'],
                         {'logged': 20, 'norm': 19, 'near': 0, 'off': 1})
        self.assertEqual(data['streak']['best'], 12)
        self.assertEqual(data['streak']['from'], '2026-11-01')
        self.assertIsNone(data['streak']['top'])
        self.assertEqual(data['weight']['start'], 79.9)
        self.assertEqual(data['weight']['end'], 78.2)
        self.assertEqual(data['weight']['change'], -1.7)
        self.assertEqual(data['weight']['goal'], 'lose')
        self.assertEqual(data['protein']['days_ok'], 100)
        self.assertEqual(data['protein']['kg'], 2.9)
        self.assertIsNone(data['workouts'])

    def test_too_little_in_the_diary(self, _):
        from tgbot.tests_notifications import eat
        for n in range(1, 5):
            eat(self.user, date(2026, 11, n))
        self.assertEqual(self.api.get('/api/recaps/').json(), [])
        response = self.api.get('/api/recaps/month/2026-11-01/')
        self.assertEqual(response.status_code, 404)

    def test_not_before_the_period_is_over(self, _):
        from tgbot.tests_notifications import eat
        for n in range(1, 9):
            eat(self.user, TODAY - timedelta(days=n))
        response = self.api.get('/api/recaps/month/2026-12-01/')
        self.assertEqual(response.status_code, 404)
        response = self.api.get('/api/recaps/year/2026-01-01/')
        self.assertEqual(response.status_code, 404)

    def test_coach_sees_own_clients_only(self, _):
        self.november()
        coach = User.objects.get(username='anna-coach')
        stranger = User.objects.create_user(
            username='other', email='other@example.com',
            password='Str0ng-pass-1', role=User.Roles.COACH,
            gender=User.Gender.MALE)
        self.api.force_authenticate(stranger)
        response = self.api.get('/api/recaps/?user=anna')
        self.assertEqual(response.status_code, 403)
        self.api.force_authenticate(coach)
        response = self.api.get('/api/recaps/month/2026-11-01/?user=anna')
        self.assertEqual(response.status_code, 200)
