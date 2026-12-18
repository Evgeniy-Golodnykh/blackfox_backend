from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from course.progress import local_today
from training.models import FoodDiary, Project
from users.models import User

from . import base, services
from .models import FoodEntry

TARGETS = dict(start_weight=80, target_calories=1800, target_protein=120,
               target_fat=60, target_carbohydrate=180, target_fiber=25,
               target_sugar=40, target_weight=75)
PHOTO_PART = {'type': 'image_url', 'image_url': {'url': 'data:x'}}


def make(name, role=User.Roles.USER, **extra):
    return User.objects.create_user(username=name,
                                    email=f'{name}@example.com',
                                    password='x', gender='female',
                                    role=role, **extra)


def photo():
    return SimpleUploadedFile('plate.jpg', b'\xff\xd8\xff photo',
                              content_type='image/jpeg')


def item(food_id='1', grams=200, name='Гречка отварная'):
    food = base.FAKE_BY_ID[food_id]
    return {'name': name, 'grams': grams, 'base': 'fatsecret',
            'base_id': food_id, 'per100': food['per100']}


@override_settings(AI_PROVIDER='fake')
@mock.patch('meals.base.CONSUMER_KEY', '')
class ReadingTests(TestCase):

    def setUp(self):
        cache.clear()
        self.user = make('eater')
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def test_photo_needs_consent(self):
        answer = self.api.post('/api/meals/photo/', {'photo': photo()},
                               format='multipart')
        self.assertEqual(answer.status_code, 409)
        self.assertTrue(answer.data['consent_needed'])

    @mock.patch('labs.reading.photo_part', return_value=PHOTO_PART)
    def test_photo_dishes_from_the_base(self, _):
        answer = self.api.post('/api/meals/photo/',
                               {'photo': photo(), 'consent': '1'},
                               format='multipart')
        self.assertEqual(answer.status_code, 200, answer.data)
        items = answer.data['items']
        self.assertEqual([i['name'] for i in items],
                         ['Гречка отварная', 'Куриная грудка', 'Огурец'])
        buckwheat, chicken, _ = items
        # The numbers come from the base, not the AI.
        self.assertEqual(buckwheat['food']['per100']['kcal'], 92)
        self.assertEqual(buckwheat['grams'], 180)
        self.assertFalse(chicken['sure'])
        self.assertEqual([o['ru'] for o in chicken['options']],
                         ['Жареная', 'Отварная', 'Запечённая'])
        self.assertEqual(chicken['options'][1]['food']['per100']['kcal'],
                         151)
        self.assertEqual(answer.data['fat'], 'tsp')
        self.assertEqual(answer.data['fats']['tsp']['grams'], 5)

    def test_text(self):
        answer = self.api.post('/api/meals/text/',
                               {'text': '2 яйца, тост и кофе с молоком',
                                'consent': True}, format='json')
        self.assertEqual(answer.status_code, 200, answer.data)
        self.assertEqual(len(answer.data['items']), 3)
        self.assertEqual(answer.data['items'][0]['food']['id'], '8')

    def test_search(self):
        answer = self.api.get('/api/meals/search/', {'q': 'гречка'})
        self.assertEqual(answer.status_code, 409)
        answer = self.api.get('/api/meals/search/',
                              {'q': 'гречка', 'consent': '1'})
        names = [r['name'] for r in answer.data['results']]
        self.assertEqual(names[:2], ['Гречка отварная', 'Гречка сухая'])
        # Latin goes straight to the base, no consent needed.
        answer = self.api.get('/api/meals/search/', {'q': 'banana'})
        self.assertEqual(answer.data['results'][0]['food']['id'], '12')

    def test_own_dish_found_first(self):
        self.api.post('/api/meals/own/', {
            'name': 'Гречка мамина', 'per100': {'kcal': 130, 'protein': 4}},
            format='json')
        answer = self.api.get('/api/meals/search/',
                              {'q': 'гречка', 'consent': '1'})
        first = answer.data['results'][0]
        self.assertEqual(first['name'], 'Гречка мамина')
        self.assertTrue(first['food']['own'])

    @mock.patch('labs.reading.photo_part', return_value=PHOTO_PART)
    def test_label(self, _):
        answer = self.api.post('/api/meals/label/',
                               {'photo': photo(), 'consent': '1'},
                               format='multipart')
        self.assertEqual(answer.status_code, 200, answer.data)
        self.assertEqual(answer.data['base'], 'label')
        self.assertEqual(answer.data['per100']['protein'], 17)
        self.assertEqual(answer.data['pack_grams'], 200)

    def test_coach_cannot(self):
        coach = make('coach', role=User.Roles.COACH)
        self.api.force_authenticate(coach)
        answer = self.api.post('/api/meals/text/', {'text': 'суп'})
        self.assertEqual(answer.status_code, 403)


class BarcodeTests(TestCase):

    def setUp(self):
        cache.clear()
        self.api = APIClient()
        self.api.force_authenticate(make('eater'))

    @mock.patch('meals.base.requests.get')
    def test_found(self, get):
        get.return_value.status_code = 200
        get.return_value.json.return_value = {'status': 1, 'product': {
            'product_name': 'Творог 5%', 'brands': 'Простоквашино',
            'product_quantity': '200', 'product_quantity_unit': 'g',
            'nutriments': {'energy-kcal_100g': 121, 'proteins_100g': 17,
                           'fat_100g': 5, 'carbohydrates_100g': 1.8}}}
        answer = self.api.get('/api/meals/barcode/4607053470126/')
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.data['name'], 'Творог 5% «Простоквашино»')
        self.assertEqual(answer.data['per100']['kcal'], 121)
        self.assertEqual(answer.data['pack_grams'], 200)
        self.assertEqual(answer.data['base'], 'off')
        # Asked once, then cached.
        self.api.get('/api/meals/barcode/4607053470126/')
        self.assertEqual(get.call_count, 1)

    @mock.patch('meals.base.requests.get')
    def test_unknown(self, get):
        get.return_value.status_code = 404
        get.return_value.json.return_value = {'status': 0}
        answer = self.api.get('/api/meals/barcode/4600000000000/')
        self.assertEqual(answer.status_code, 404)


@mock.patch('meals.base.CONSUMER_KEY', '')
class DiaryTests(TestCase):

    def setUp(self):
        cache.clear()
        self.user = make('eater')
        Project.objects.create(user=self.user, coach=make(
            'coach', role=User.Roles.COACH), start_date=local_today(
            self.user) - timedelta(30), **TARGETS)
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.today = local_today(self.user)

    def save(self, *items, meal='lunch', date=None):
        return self.api.post('/api/meals/', {
            'date': (date or self.today).isoformat(), 'meal': meal,
            'source': 'photo', 'items': list(items)}, format='json')

    def test_without_fatsecret_day_is_summed(self):
        answer = self.save(item('1', 200), item('4', 150, 'Курица'))
        self.assertEqual(answer.status_code, 201, answer.data)
        self.assertEqual(answer.data['kcal'], 184 + 297)
        self.save(item('7', 100, 'Огурец'), meal='dinner')
        day = FoodDiary.objects.get(user=self.user, date=self.today)
        self.assertEqual(day.calories_actual, 184 + 297 + 15)
        self.assertEqual(day.calories_target, 1800)
        self.assertAlmostEqual(day.protein_actual, 6.8 + 44.25 + 0.7)
        # The day's screen shows them by meals.
        answer = self.api.get('/api/fatsecret/foods_daily/',
                              {'date': self.today.isoformat()})
        entries = answer.data['food_entries']['food_entry']
        self.assertEqual([e['meal'] for e in entries],
                         ['Lunch', 'Lunch', 'Dinner'])
        self.assertEqual(entries[0]['food_entry_name'], 'Гречка отварная')
        # Removing one counts the day again.
        self.api.delete(f'/api/meals/{entries[2]["bfn_id"]}/')
        day.refresh_from_db()
        self.assertEqual(day.calories_actual, 184 + 297)

    def manual(self, kcal, **macros):
        return self.api.post('/api/fooddiary/manual/', {
            'date': self.today.isoformat(), 'calories': kcal, **macros},
            format='json')

    def test_delete_last_dish(self):
        self.save(item(), date=self.today - timedelta(1))
        pk = self.save(item()).data['saved'][0]
        self.assertEqual(self.api.delete(f'/api/meals/{pk}/').status_code,
                         204)
        self.assertFalse(FoodDiary.objects.filter(date=self.today).exists())
        self.assertEqual(FoodDiary.objects.count(), 1)

    def test_manual_then_dishes_then_delete(self):
        self.manual(800, protein=40)
        a = self.save(item()).data['saved'][0]
        b = self.save(item()).data['saved'][0]
        day = FoodDiary.objects.get()
        self.assertEqual(day.calories_actual, 1168)
        self.assertAlmostEqual(day.protein_actual, 53.6)
        for pk in (a, b):
            self.api.delete(f'/api/meals/{pk}/')
        day.refresh_from_db()
        self.assertEqual(day.calories_actual, 800)
        self.assertEqual(day.protein_actual, 40)
        self.assertIsNone(day.fat_actual)

    def test_manual_is_whole_day_not_an_extra_meal(self):
        a = self.save(item()).data['saved'][0]
        self.assertEqual(self.manual(100).status_code, 400)
        self.assertEqual(self.manual(500, protein=2).status_code, 400)
        self.assertEqual(FoodDiary.objects.get().calories_actual, 184)
        for _ in range(2):
            self.assertEqual(self.manual(500).status_code, 200)
        day = FoodDiary.objects.get()
        self.assertEqual(day.calories_actual, 500)
        self.assertAlmostEqual(day.protein_actual, 6.8)
        self.save(item())
        day.refresh_from_db()
        self.assertEqual(day.calories_actual, 684)
        self.api.delete(f'/api/meals/{a}/')
        day.refresh_from_db()
        self.assertEqual(day.calories_actual, 500)

    def test_no_project_cleanup_based_on_food(self):
        from django.conf import settings

        self.assertNotIn('api.cron.delete_inactive_projects',
                         [job[1] for job in settings.CRONJOBS])

    def test_empty_day(self):
        answer = self.api.get('/api/fatsecret/foods_daily/',
                              {'date': self.today.isoformat()})
        self.assertIsNone(answer.data['food_entries'])

    def test_checks(self):
        self.assertEqual(self.save().status_code, 400)
        future = self.today + timedelta(1)
        self.assertEqual(self.save(item(), date=future).status_code, 400)
        bad = {**item(), 'per100': {'kcal': 5000}}
        self.assertEqual(self.save(bad).status_code, 400)
        answer = self.api.post('/api/meals/', {
            'date': self.today.isoformat(), 'meal': 'brunch',
            'items': [item()]}, format='json')
        self.assertEqual(answer.status_code, 400)

    def test_recent(self):
        # Yesterday's and today's lunch were the same: offered once.
        self.save(item('1', 200), item('7', 80, 'Огурец'),
                  date=self.today - timedelta(1))
        self.save(item('1', 200), item('7', 80, 'Огурец'))
        self.save(item('11', 250, 'Овсянка'), meal='breakfast')
        answer = self.api.get('/api/meals/')
        recent = answer.data['recent']
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[0]['names'], 'Овсянка')
        self.assertEqual(recent[1]['names'], 'Гречка отварная, Огурец')
        self.assertEqual(recent[1]['items'][0]['per100']['kcal'], 92)
        self.assertFalse(answer.data['fatsecret'])


class FakeSession:
    """FatSecret's diary for a linked client."""

    def __init__(self, diary):
        self.diary = diary
        self.posted = []

    def post(self, url, data, timeout=None):
        self.posted.append(data)
        answer = mock.Mock()
        if data['method'] == 'food_entry.create':
            entry_id = str(100 + len(self.diary))
            self.diary.append({
                'food_entry_id': entry_id, 'meal': 'Lunch',
                'food_entry_name': data['food_entry_name'],
                'calories': '184', 'protein': '6.8', 'fat': '1.2',
                'carbohydrate': '39.8', 'fiber': '5.4', 'sugar': '1.8'})
            answer.json.return_value = {'food_entry_id': {'value': entry_id}}
        else:
            self.diary[:] = [e for e in self.diary if e['food_entry_id']
                             != data['food_entry_id']]
            answer.json.return_value = {'success': {'value': '1'}}
        return answer

    def get(self, url, params=None, timeout=None):
        answer = mock.Mock()
        if params['method'] == 'weights.get_month.v2':
            answer.json.return_value = {'month': {'day': []}}
        else:
            diary = [dict(e) for e in self.diary]
            answer.json.return_value = {'food_entries': {
                'food_entry': diary} if diary else None}
        return answer

    def close(self):
        pass


@mock.patch('meals.base.CONSUMER_KEY', '')
class FatSecretTests(TestCase):

    def setUp(self):
        cache.clear()
        self.user = make('linked', fatsecret_token='t',
                         fatsecret_secret='s')
        Project.objects.create(user=self.user, coach=make(
            'coach', role=User.Roles.COACH), start_date=local_today(
            self.user) - timedelta(3), **TARGETS)
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.today = local_today(self.user)
        self.fs = FakeSession([])
        patcher = mock.patch('fatsecret.tools.fatsecret.get_session',
                             return_value=self.fs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_base_dish_goes_into_fatsecret_label_stays_here(self):
        label = {'name': 'Творог 5%', 'grams': 200, 'base': 'label',
                 'per100': {'kcal': 121, 'protein': 17}}
        answer = self.api.post('/api/meals/', {
            'date': self.today.isoformat(), 'meal': 'lunch',
            'source': 'photo', 'items': [item('1', 200), label]},
            format='json')
        self.assertEqual(answer.status_code, 201, answer.data)
        self.assertEqual(answer.data['in_fatsecret'], 1)
        created = self.fs.posted[0]
        self.assertEqual(created['food_entry_name'], 'Гречка отварная')
        self.assertEqual(created['number_of_units'], 2.0)
        self.assertEqual(created['meal'], 'lunch')
        # The day: FatSecret's dish plus ours on top.
        day = FoodDiary.objects.get(user=self.user, date=self.today)
        self.assertEqual(day.calories_actual, 184 + 242)
        answer = self.api.get('/api/fatsecret/foods_daily/',
                              {'date': self.today.isoformat()})
        entries = answer.data['food_entries']['food_entry']
        self.assertEqual([e['food_entry_name'] for e in entries],
                         ['Гречка отварная', 'Творог 5%'])
        self.assertTrue(all(e.get('bfn_id') for e in entries))
        self.assertEqual([bool(e.get('only_bfn')) for e in entries],
                         [False, True])
        # Removed here — removed in FatSecret too.
        self.api.delete(f'/api/meals/{entries[0]["bfn_id"]}/')
        self.assertEqual(self.fs.diary, [])
        day = FoodDiary.objects.get(user=self.user, date=self.today)
        self.assertEqual(day.calories_actual, 242)

    def test_fatsecret_refuses_dish_is_not_kept_apart(self):
        label = {'name': 'Творог 5%', 'grams': 100, 'base': 'label',
                 'per100': {'kcal': 121, 'protein': 17}}
        with mock.patch.object(self.fs, 'post',
                               side_effect=OSError('down')):
            answer = self.api.post('/api/meals/', {
                'date': self.today.isoformat(), 'meal': 'dinner',
                'items': [item('1', 100), label]}, format='json')
        # FatSecret's diary is the one truth: the refused dish goes back
        # to the client to add again; the label (FatSecret can't hold it)
        # stays here on top of the day.
        self.assertEqual(answer.data['failed'], ['Гречка отварная'])
        self.assertEqual(answer.data['kcal'], 121)
        self.assertEqual(list(FoodEntry.objects.values_list(
            'name', flat=True)), ['Творог 5%'])
        self.assertEqual(services.extras(self.user, self.today).count(), 1)
        day = FoodDiary.objects.get(user=self.user, date=self.today)
        self.assertEqual(day.calories_actual, 121)

    def test_left_over_copy_goes_and_reading_pulls_fresh_days(self):
        # A copy kept here before, which FatSecret's diary doesn't have.
        FoodEntry.objects.create(
            user=self.user, date=self.today, meal='lunch', name='Гречка',
            grams=100, kcal=92, source='photo', base='fatsecret',
            base_id='1')
        FoodDiary.objects.create(user=self.user, date=self.today,
                                 calories_actual=92)
        answer = self.api.get('/api/fooddiary/',
                              {'user': self.user.username})
        self.assertEqual(answer.status_code, 200)
        self.assertFalse(FoodEntry.objects.exists())
        self.assertFalse(FoodDiary.objects.filter(
            user=self.user, date=self.today).exists())
        # Something added in FatSecret itself shows on the next read,
        # not more often than every 2 minutes.
        self.fs.diary.append({
            'food_entry_id': '7', 'meal': 'Dinner', 'food_entry_name': 'Суп',
            'calories': '200', 'protein': '5', 'fat': '5',
            'carbohydrate': '30', 'fiber': '1', 'sugar': '2'})
        self.api.get('/api/fooddiary/', {'user': self.user.username})
        self.assertFalse(FoodDiary.objects.filter(
            user=self.user, date=self.today).exists())
        cache.clear()
        self.api.get('/api/fooddiary/', {'user': self.user.username})
        day = FoodDiary.objects.get(user=self.user, date=self.today)
        self.assertEqual(day.calories_actual, 200)


@mock.patch('meals.base.CONSUMER_KEY', '')
class FatSecretFailureTests(TestCase):
    """A dish removed here comes back on the next sync if FatSecret still
    has it; a slow answer must not leave a second copy here."""

    def setUp(self):
        cache.clear()
        self.user = make('linked2', fatsecret_token='t',
                         fatsecret_secret='s')
        Project.objects.create(user=self.user, coach=make(
            'coach2', role=User.Roles.COACH), start_date=local_today(
            self.user) - timedelta(3), **TARGETS)
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.today = local_today(self.user)
        self.fs = FakeSession([])
        patcher = mock.patch('fatsecret.tools.fatsecret.get_session',
                             return_value=self.fs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add(self):
        return self.api.post('/api/meals/', {
            'date': self.today.isoformat(), 'meal': 'lunch',
            'items': [item('1', 200)]}, format='json')

    def test_fatsecret_keeps_it_so_we_keep_it(self):
        self.add()
        entry = FoodEntry.objects.get()
        real_post = self.fs.post

        def refuse(url, data, timeout=None):
            if data['method'] == 'food_entry.delete':
                answer = mock.Mock()
                answer.json.return_value = {'error': {'code': 8,
                                                      'message': 'sig'}}
                return answer
            return real_post(url, data, timeout)

        with mock.patch.object(self.fs, 'post', side_effect=refuse):
            answer = self.api.delete(f'/api/meals/{entry.id}/')
        self.assertEqual(answer.status_code, 502)
        self.assertTrue(FoodEntry.objects.filter(pk=entry.pk).exists())
        # Once FatSecret takes it out, ours goes too.
        answer = self.api.delete(f'/api/meals/{entry.id}/')
        self.assertEqual(answer.status_code, 204)
        self.assertEqual(self.fs.diary, [])
        self.assertFalse(FoodEntry.objects.exists())

    def test_slow_answer_but_written_is_not_doubled(self):
        real_post = self.fs.post

        def slow(url, data, timeout=None):
            real_post(url, data, timeout)  # FatSecret wrote it…
            raise OSError('timed out')     # …but we never heard back

        with mock.patch.object(self.fs, 'post', side_effect=slow):
            answer = self.add()
        self.assertEqual(answer.data['missed'], 0)
        entry = FoodEntry.objects.get()
        self.assertEqual(entry.fatsecret_entry_id, '100')
        day = self.api.get('/api/fatsecret/foods_daily/',
                           {'date': self.today.isoformat()})
        entries = day.data['food_entries']['food_entry']
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['bfn_id'], entry.id)

    def test_deleted_in_fatsecret_goes_here_too(self):
        self.add()
        self.assertEqual(len(self.api.get('/api/meals/').data['recent']), 1)
        self.fs.diary.clear()  # the client removed it in FatSecret itself
        cache.clear()
        answer = self.api.get('/api/meals/')
        self.assertEqual(answer.data['recent'], [])
        self.assertFalse(FoodEntry.objects.exists())
        day = FoodDiary.objects.filter(user=self.user, date=self.today)
        self.assertFalse(day.exists())

    def test_day_view_and_sync_drop_it_too(self):
        self.add()
        self.fs.diary.clear()
        answer = self.api.get('/api/fatsecret/foods_daily/',
                              {'date': self.today.isoformat()})
        self.assertIsNone(answer.data['food_entries'])
        self.assertFalse(FoodEntry.objects.exists())
        # And the nightly sync, for days nobody opens.
        self.add()
        self.fs.diary.clear()
        from fatsecret.tools import get_fooddiary_objects
        get_fooddiary_objects(self.user, recheck_days=1)
        self.assertFalse(FoodEntry.objects.exists())

    def test_fatsecret_error_keeps_ours(self):
        self.add()
        with mock.patch.object(self.fs, 'get') as get:
            get.return_value.json.return_value = {'error': {'code': 9}}
            self.api.get('/api/fatsecret/foods_daily/',
                         {'date': self.today.isoformat()})
        self.assertTrue(FoodEntry.objects.exists())

    def test_delete_a_dish_added_in_fatsecret_itself(self):
        self.fs.diary.append({
            'food_entry_id': '55', 'meal': 'Dinner', 'food_entry_name': 'Суп',
            'calories': '200', 'protein': '5', 'fat': '5',
            'carbohydrate': '30', 'fiber': '1', 'sugar': '2'})
        url = f'/api/meals/fatsecret/55/?date={self.today.isoformat()}'
        self.assertEqual(self.api.delete(url).status_code, 204)
        self.assertEqual(self.fs.diary, [])
        self.assertFalse(FoodDiary.objects.filter(
            user=self.user, date=self.today).exists())
