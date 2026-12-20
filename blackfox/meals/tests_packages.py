from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from course.progress import local_today
from fatsecret.tools import merged_month, unix_date_converter
from tgbot.cards import food_day
from training.models import FoodDiary, Project
from users.models import User

from .models import FoodEntry, PackagedProduct
from .tests import FakeSession, TARGETS, make, photo

CODE = '4006381333931'
SCAN = {'base': 'label', 'base_id': CODE, 'name': 'Молоко',
        'grams': 200, 'pack_grams': 500,
        'per100': {'kcal': 60, 'protein': 3.1, 'carbs': 5, 'fat': 3}}


class PackageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make('scanner', fatsecret_token='t', fatsecret_secret='s')
        self.today = local_today(self.user)
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.fs = FakeSession([])
        session = mock.patch('fatsecret.tools.fatsecret.get_session',
                             return_value=self.fs)
        session.start()
        self.addCleanup(session.stop)

    def save(self, **changes):
        answer = self.api.post('/api/meals/', {
            'date': self.today.isoformat(), 'meal': 'lunch',
            'source': 'barcode', 'items': [dict(SCAN, **changes)]},
            format='json')
        self.assertEqual(answer.status_code, 201, answer.data)
        return answer.data['saved'][0]

    def day(self):
        return self.api.get('/api/fatsecret/foods_daily/', {
            'date': self.today.isoformat()}).json()

    def week(self):
        return self.api.get('/api/fatsecret/foods_weekly/?meta=1').json()

    def test_return_after_outage(self):
        with mock.patch.object(self.fs, 'get', side_effect=OSError):
            self.save(base='off')
            self.api = APIClient()
            self.api.force_authenticate(User.objects.get(pk=self.user.pk))
            self.assertTrue(self.day()['partial'])
            self.assertEqual(len(self.day()['food_entries']['food_entry']), 1)
            self.assertEqual(self.week()['foods']['Молоко']['calories'], 120)
            self.assertEqual(FoodDiary.objects.get().protein_actual, 6.2)
            self.assertEqual(food_day(self.user, self.today)[1][0]['calories'],
                             120)
        self.assertFalse(self.day()['partial'])
        self.assertEqual(self.week()['foods']['Молоко']['calories'], 120)
        self.assertEqual(FoodDiary.objects.get().calories_actual, 120)

    def test_partial_response_does_not_drop_local_food(self):
        self.save()
        with mock.patch.object(self.fs, 'get') as get:
            get.return_value.json.return_value = {'error': {'code': 9}}
            day = self.day()
            self.assertTrue(day['partial'])
            self.assertEqual(day['food_entries']['food_entry'][0]['bfn_id'],
                             FoodEntry.objects.get().pk)

    def test_disconnected_and_catalog(self):
        self.user.fatsecret_token = self.user.fatsecret_secret = ''
        self.user.save()
        self.save()
        self.save(grams=100)
        self.assertEqual(PackagedProduct.objects.count(), 1)
        self.assertEqual(self.week()['foods']['Молоко']['calories'], 180)
        self.assertEqual(food_day(self.user, self.today)[0][0]['calories'],
                         180)
        cache.clear()
        url = f'/api/meals/barcode/{CODE}/'
        with mock.patch('meals.base.barcode', return_value=None) as external:
            answer = self.api.get(url).json()
            self.assertEqual(answer['per100']['protein'], 3.1)
            self.assertEqual(answer['pack_grams'], 500)
            external.assert_not_called()
            self.api.force_authenticate(make('other'))
            self.assertEqual(self.api.get(url).status_code, 404)
            PackagedProduct.objects.update(verified=True)
            self.assertEqual(self.api.get(url).json()['name'], 'Молоко')

    def test_invalid_barcode_still_counts(self):
        self.save(base_id='4006381333932')
        self.assertFalse(PackagedProduct.objects.exists())
        self.assertEqual(FoodDiary.objects.get().calories_actual, 120)

    def test_month_and_failed_reload(self):
        Project.objects.create(user=self.user, coach=make(
            'coach', role=User.Roles.COACH),
            start_date=self.today - timedelta(1), **TARGETS)
        self.save()
        day = {'date_int': str(unix_date_converter(self.today)),
               'calories': '200'}
        month = merged_month(self.user, self.today, {'month': {'day': day}})
        self.assertEqual(float(month['month']['day'][0]['calories']), 320)
        with mock.patch.object(self.fs, 'get') as get:
            get.return_value.json.return_value = {'error': {'message': 'x'}}
            self.assertEqual(self.api.post('/api/fooddiary/?reload=1')
                             .status_code, 400)
        self.assertEqual(FoodDiary.objects.get().calories_actual, 120)

    def test_during_outage_keep_other_calories(self):
        FoodDiary.objects.create(user=self.user, date=self.today,
                                 calories_actual=700)
        with mock.patch.object(self.fs, 'get', side_effect=OSError):
            pk = self.save()
            self.assertEqual(FoodDiary.objects.get().calories_actual, 820)
            self.api.delete(f'/api/meals/{pk}/')
            self.assertEqual(FoodDiary.objects.get().calories_actual, 700)
        self.assertTrue(PackagedProduct.objects.exists())

    def test_scans_survive_reload_and_external_deletion(self):
        Project.objects.create(user=self.user, coach=make(
            'coach', role=User.Roles.COACH),
            start_date=self.today, **TARGETS)
        self.fs.diary.append({'food_entry_id': '99', 'meal': 'Lunch',
                              'food_entry_name': 'Рис', 'calories': '210'})
        self.save()
        self.save(grams=100, base='off')
        old = self.today - timedelta(120)
        FoodDiary.objects.create(user=self.user, date=old, calories_actual=500)
        for _ in range(2):
            self.assertEqual(self.api.post('/api/fooddiary/?reload=1')
                             .status_code, 201)
            self.assertEqual(FoodDiary.objects.get(date=self.today)
                             .calories_actual, 390)
            self.assertEqual(len(self.day()['food_entries']['food_entry']), 3)
        self.fs.diary.clear()
        self.api.post('/api/fooddiary/?reload=1')
        self.assertEqual(FoodDiary.objects.get(date=self.today)
                         .calories_actual, 180)
        self.assertEqual(FoodEntry.objects.count(), 2)
        self.assertEqual(FoodDiary.objects.get(date=old).calories_actual, 500)

    def test_corrected_weight_in_grams_and_portions(self):
        for units, expected in [(100, 250), (1, 2.5)]:
            cache.clear()
            serving = {'serving_id': '1', 'number_of_units': str(units),
                       'metric_serving_unit': 'g',
                       'metric_serving_amount': '100'}
            food = {'servings': {'serving': serving}}
            with mock.patch('meals.base.CONSUMER_KEY', 'test'), mock.patch(
                    'meals.base.call', return_value={'food': food}):
                self.save(base='fatsecret', grams=250, name='Макароны')
            self.assertEqual(self.fs.posted[-1]['number_of_units'], expected)

    def test_local_then_external(self):
        self.save(name='Milk')
        url = '/api/meals/search/?q=milk'
        other = dict(SCAN, id='123', name='Milk 1%')
        with mock.patch('meals.base.search', return_value=[other, other]):
            rows = self.api.get(url).json()['results']
            self.assertEqual([r['name'] for r in rows], ['Milk', 'Milk 1%'])

    def test_label_votes_and_duplicate_admin(self):
        from django.contrib import admin
        from django.test import RequestFactory

        from meals import catalog
        for u in (self.user, make('second')):
            self.api.force_authenticate(u)
            catalog.note_label(u, dict(SCAN, id=CODE))
            self.save()
            self.save()
            self.assertEqual(PackagedProduct.objects.filter(
                verified=True).count(), int(u != self.user))
        req = RequestFactory().get('/')
        req.user = self.user
        product = PackagedProduct.objects.get(verified=False)
        model_admin = admin.site._registry[PackagedProduct]
        form = model_admin.get_form(req, product)(
            {'name': 'Молоко', 'verified': 'on'}, instance=product)
        self.assertIn('verified', form.errors)

    def test_manual_requires_three_matching_accounts(self):
        self.save(base='off')
        self.api.force_authenticate(make('different'))
        self.save(name='Другой продукт')
        self.api.force_authenticate(make('second'))
        self.save()
        self.assertFalse(PackagedProduct.objects.filter(verified=True))
        self.api.force_authenticate(make('third'))
        self.save()
        self.assertEqual(PackagedProduct.objects.filter(verified=True).count(),
                         1)

    def test_off_requires_matching_server_data_and_plausible_macros(self):
        for kcal, verified in [(700, False), (60, True)]:
            values = dict(SCAN['per100'], fiber=0, sugar=0, kcal=kcal)
            cache.set(f'meals:off:{CODE}', dict(SCAN, per100=values))
            self.save(base='off', per100=values)
            self.assertEqual(PackagedProduct.objects.get().verified, verified)

    def test_scanned_code_survives_label_and_russian_search(self):
        with mock.patch('meals.reading.image'), mock.patch(
                'meals.base.barcode', return_value=None), mock.patch(
                'meals.reading.ask', return_value=SCAN):
            result = self.api.post('/api/meals/label/', {
                'barcode': CODE, 'consent': '1', 'photo': photo()},
                format='multipart').json()
        self.assertEqual(result['id'], CODE)
        self.save(base_id=result['id'], per100=result['per100'])
        self.assertEqual(PackagedProduct.objects.get().source, 'label')
        params = {'q': 'молоко', 'consent': '1'}
        with mock.patch('meals.reading.ask', return_value={
                'items': [{'ru': 'Молоко 2%', 'en': 'milk'}]}), mock.patch(
                'meals.reading.matched', return_value=dict(SCAN, id='2')):
            rows = self.api.get('/api/meals/search/', params).json()['results']
        self.assertEqual([r['name'] for r in rows], ['Молоко', 'Молоко 2%'])

    def resize(self, path, grams=150):
        return self.api.patch(f'/api/meals/{path}/', {
            'date': self.today.isoformat(), 'grams': grams}, format='json')

    def test_resize_package_updates_day_and_week(self):
        self.save()
        pk = FoodEntry.objects.get().pk
        self.assertEqual(self.resize(pk).status_code, 200)
        self.assertEqual(FoodEntry.objects.get().grams, 150)
        self.assertEqual(FoodDiary.objects.get().calories_actual, 90)
        self.assertEqual(self.week()['foods']['Молоко']['calories'], 90)
        self.assertEqual(self.day()['food_entries']['food_entry'][0]['grams'],
                         '150')
        self.assertFalse(self.fs.posted)

    def test_resize_is_private_and_validated(self):
        self.save()
        pk = FoodEntry.objects.get().pk
        for bad in [0, -5, 3001, 'nan', 'inf']:
            self.assertEqual(self.resize(pk, bad).status_code, 400)
        self.api.force_authenticate(make('other'))
        self.assertEqual(self.resize(pk).status_code, 400)
        self.assertEqual(FoodEntry.objects.get().grams, 200)

    def test_edit_remote_serving_in_place(self):
        item = {'food_entry_id': '55', 'food_entry_name': 'Творог',
                'food_id': '17', 'serving_id': '88', 'meal': 'Lunch',
                'number_of_units': '2', 'calories': '200',
                'protein': '10', 'fat': '4', 'carbohydrate': '31'}
        self.fs.diary.append(item)
        servings = [{'serving_id': '11', 'metric_serving_unit': 'g',
                     'metric_serving_amount': '100', 'number_of_units': '100'},
                    {'serving_id': '88', 'metric_serving_unit': 'g',
                     'metric_serving_amount': '100', 'number_of_units': '1'}]

        def edit(url, data, timeout):
            self.assertEqual(data['method'], 'food_entry.edit')
            self.assertEqual(data['number_of_units'], 1.5)
            item.update(number_of_units='1.5', calories='150')

        food = {'food': {'servings': {'serving': servings}}}
        lookup = mock.patch('meals.base.call', return_value=food)
        with lookup, mock.patch.object(
                self.fs, 'post', side_effect=edit) as post:
            self.assertEqual(self.api.get(
                '/api/meals/serving/17/88/').json()['unit_grams'], 100)
            result = self.resize('fatsecret/55')
            self.assertEqual(result.status_code, 200, result.data)
            post.assert_called_once()
        self.assertEqual(FoodDiary.objects.get().calories_actual, 150)
        self.assertEqual(len(self.fs.diary), 1)

    def test_remote_grams_and_failed_confirmation(self):
        self.fs.diary.append({
            'food_entry_id': '24', 'food_entry_name': 'Сыр',
            'food_entry_description': '42,5 г Сыр', 'number_of_units': '42.5',
            'meal': 'Lunch', 'calories': '130'})
        self.assertEqual(self.day()['food_entries']['food_entry'][0]['grams'],
                         '42.5')
        with mock.patch.object(self.fs, 'post') as post:
            self.assertEqual(self.resize('fatsecret/24').status_code, 502)
            self.assertEqual(post.call_args.kwargs['data']['number_of_units'],
                             150)
            self.assertEqual(self.resize('fatsecret/22').status_code, 502)
            post.assert_called_once()

    def test_localized_serving(self):
        from meals.portions import serving_size
        rows = [{'serving_id': str(i), 'metric_serving_unit': unit,
                 'metric_serving_amount': '60', 'number_of_units': '2'}
                for i, unit in enumerate([' Г ', 'гр.', 'ml'], 1)]
        food = {'food': {'servings': {'serving': rows}}}
        with mock.patch('meals.base.call', return_value=food):
            self.assertEqual(serving_size('98301', '1'), 30)
            self.assertEqual(serving_size('98301', '2'), 30)
            self.assertEqual(serving_size('98301', '3'), 0)

    def test_existing_single_serving_checks_total(self):
        from meals import diary_catalog, portions
        single = dict(food_id='174', serving_id='26', number_of_units='1',
                      food_entry_description='1 порция, 53 г',
                      calories='170', fat='8', protein='11',
                      carbohydrate='7.5')
        diary_catalog.remember(self.user, [single])
        item = dict(single, number_of_units='2', calories='340', fat='16',
                    protein='22', carbohydrate='15', food_entry_id='8',
                    food_entry_description='2 порции (106 г)', meal='Lunch')
        self.fs.diary.append(item)
        self.assertEqual(self.day()['food_entries']['food_entry'][0]['grams'],
                         '106')
        self.assertEqual(portions.target_units(item, 53, self.user), 1)
        for change in [dict(serving_id='27'), dict(food_id='175'),
                       dict(fat='32')]:
            self.assertEqual(portions.known_weight(
                dict(item, **change), self.user), 212)
        self.assertEqual(portions.known_weight(item, make('other')), 212)

    def test_separate_portion_count(self):
        from meals.portions import known_weight, target_units
        item = {'food_entry_id': '54', 'food_entry_name': 'Marshick',
                'food_entry_description': 'порция (53 г)',
                'number_of_units': '2', 'meal': 'Breakfast', 'calories': '340'}
        self.fs.diary.append(item)
        self.assertEqual(self.day()['food_entries']['food_entry'][0]['grams'],
                         '106')
        self.assertEqual(target_units(item, 53), 1)
        for desc, grams in [('2 порции (53 г)', 106), ('106 г', 106),
                            ('порция (53 мл)', 0), ('Marshick (53 г)', 0)]:
            self.assertEqual(known_weight(dict(
                item, food_entry_description=desc,
                food_entry_name='Marshick (53 г)')), grams)

    def test_general_serving_weights(self):
        from meals.portions import known_weight, target_units
        for line, count, grams in [
                ('2 :custom:2 порции (по 53 г)', 2, 106),
                ('2 порции (53 г каждая)', 2, 106),
                ('2 порции (53 г/порция)', 2, 106),
                ('2 :custom:2s x 1 порция (53 г)', 2, 106),
                ('2 порции (106 г всего)', 2, 0),
                ('2 порции (по 53 мл)', 2, 0),
                ('3 порции (10 г на порцию)', 3, 30),
                ('3 :custom:3 порции (10 г на порцию)', 3, 30),
                ('2.5 servings (10 g per serving)', 2.5, 25),
                ('3 порции (10 мл на порцию)', 3, 0),
                ('3 порции (30 г всего)', 3, 0),
                ('1 ч. л. (5 г)', 1, 5),
                ('2 :custom:ломтик (15 г)', 2, 30),
                ('1/2 :custom:чайная ложка, 5 г', .5, 2.5),
                ('½ × 1 столовая ложка, 14 г', .5, 7),
                ('2 ломтика (15 г)', 2, 30),
                ('1½ x 1 тонкий слайс (20 г)', 1.5, 30),
                ('1 wedge (25 g)', 1, 25),
                ('0,03 кг', 1, 30),
                ('5 1/2 г', 1, 5.5),
                ('1 ч. л. (5 мл)', 1, 0),
                ('2 ломтика', 2, 0),
                ('1 штука (30-40 г)', 1, 0),
                ('1 порция', 1, 0)]:
            name = 'Продукт (200 г)'
            item = {'food_entry_description': line + ' ' + name,
                    'food_entry_name': name, 'number_of_units': count}
            self.assertEqual(known_weight(item), grams, line)
            if grams:
                self.assertEqual(target_units(item, grams * 2), 2 * count)

    def test_exact_serving_description(self):
        from meals.portions import serving_size
        rows = [{'serving_id': '11', 'number_of_units': '1',
                 'metric_serving_unit': 'g', 'metric_serving_amount': '100'},
                {'serving_id': '12', 'number_of_units': '2',
                 'serving_description': '2 ломтика (15 г)'},
                {'serving_id': '15', 'number_of_units': '1',
                 'serving_description': 'порция (53 г)'},
                {'serving_id': '13', 'number_of_units': '1',
                 'serving_description': '1 tsp (5 ml)'}]
        food = {'food': {'servings': {'serving': rows}}}
        with mock.patch('meals.base.call', return_value=food):
            self.assertEqual(serving_size('96', '12'), 15)
            self.assertEqual(serving_size('96', '13'), 0)
            self.assertEqual(serving_size('96', '14'), 0)
            self.assertEqual(serving_size('96', '15'), 53)

    def test_custom_grams(self):
        from meals.portions import known_weight, target_units
        for line, units, grams in [
                ('1 порция, 53 г', 1, 53),
                ('1 :custom:1 порция, 53 г Marshick Брауни', 1, 53),
                ('1 порция (30 г) Marshick Protein Marshmallow', 1, 30),
                ('3/4 x 1 порция, 30 г', .75, 22.5),
                ('1/2 :custom:1/2 x 1 порция, 53 г Брауни', .5, 26.5),
                ('1 порция, 53 мл', 1, 0),
                ('1 порция (53 г', 1, 0),
                ('3/4 :custom:3/4 x 1 порция (30 г) Мюсли', .75, 22.5),
                ('1 :custom:100 г Творог', 1, 100),
                ('1 1/2 :custom:150s г Творог', 1.5, 150),
                ('1/4 :custom:25 г Шоколад', .25, 25),
                ('1 1/2 × 1 порция (30 г)', 1.5, 45),
                ('1 :custom:1/0 x 1 порция (30 г)', 1, 0),
                ('1/2 :custom:1/2 x 1 батончик (50 г) SOJ Marshick',
                 .5, 25),
                ('1 :custom:1 упаковка (42,5 гр.) Брауни', 1, 42.5),
                ('1/2 :custom:1/2 × 50 г Брауни', .5, 25),
                ('2 x 1 штука (35 г) Брауни', 2, 70),
                ('1 батончик Marshick 100 г', 1, 0),
                ('1/2 x 1 упаковка (50 мл)', .5, 0),
                ('1 :custom:250 мл Напиток', 1, 0),
                ('1 :custom:пачка Сыр 150 г', 1, 0)]:
            entry = {'food_entry_description': line, 'number_of_units': units}
            self.assertEqual(known_weight(entry), grams, line)
            if grams:
                self.assertEqual(target_units(entry, grams * 2), 2 * units)

    def test_per_serving_resize(self):
        item = {'food_entry_id': '53', 'food_entry_name': 'Сыр Российский',
                'food_entry_description': '3 порции (10 г на порцию)',
                'number_of_units': '3', 'meal': 'Lunch', 'calories': '108'}
        self.fs.diary.append(item)
        self.assertEqual(self.day()['food_entries']['food_entry'][0]['grams'],
                         '30')

        def update(url, data, timeout):
            self.assertEqual(data['number_of_units'], 3.5)
            item.update(number_of_units='3.5', calories='126',
                        food_entry_description='3,5 порции (10 г на порцию)')

        with mock.patch.object(self.fs, 'post', side_effect=update) as post:
            self.assertEqual(self.resize('fatsecret/53', 35).status_code, 200)
            post.assert_called_once()
        self.assertEqual(self.day()['food_entries']['food_entry'][0]['grams'],
                         '35')
        self.assertEqual(FoodDiary.objects.get().calories_actual, 126)

    def test_custom_resize_rechecked(self):
        item = {'food_entry_id': '52', 'food_entry_name': 'Мюсли',
                'food_entry_description': '3/4 :custom:3/4 x 1 порция (30 г)',
                'number_of_units': '.75', 'meal': 'Lunch', 'calories': '105'}
        self.fs.diary.append(item)
        self.assertEqual(self.day()['food_entries']['food_entry'][0]['grams'],
                         '22.5')

        def update(url, data, timeout):
            item.update(number_of_units=str(data['number_of_units']),
                        food_entry_description='1 :custom:30 г Мюсли',
                        calories='140')

        with mock.patch.object(self.fs, 'post', side_effect=update) as post:
            self.assertEqual(self.resize('fatsecret/52', 30).status_code, 200)
            self.assertEqual(post.call_args.kwargs['data']['number_of_units'],
                             1)
        self.assertEqual(FoodDiary.objects.get().calories_actual, 140)

    def test_import_reference_is_private_and_idempotent(self):
        from meals import diary_catalog
        from meals.models import DiaryProduct

        self.fs.diary.append({
            'food_entry_id': '23', 'food_id': '1', 'serving_id': '440',
            'food_entry_name': 'Гречка любимая', 'number_of_units': '1',
            'meal': 'Lunch', 'calories': '92'})
        self.day()
        self.day()
        self.assertEqual(DiaryProduct.objects.count(), 1)
        self.assertFalse(PackagedProduct.objects.exists())
        self.assertFalse(FoodEntry.objects.exists())
        rows = self.api.get('/api/meals/search/', {'q': 'любимая'})
        self.assertEqual(rows.json()['results'][0]['food']['id'], '1')
        other = make('other', fatsecret_token='t', fatsecret_secret='s')
        self.assertEqual(diary_catalog.search(other, 'любимая'), [])
        cache.clear()
        self.assertEqual(diary_catalog.search(self.user, 'любимая'), [])

    def test_timeout_does_not_claim_existing_external_entry(self):
        from .tests import item

        self.fs.diary.append({
            'food_entry_id': '77', 'meal': 'Lunch', 'food_id': '1',
            'food_entry_name': 'Гречка отварная', 'calories': '184'})
        with mock.patch.object(self.fs, 'post', side_effect=TimeoutError()):
            response = self.api.post('/api/meals/', {
                'date': self.today.isoformat(), 'meal': 'lunch',
                'items': [item('1', 200)]}, format='json')
        self.assertEqual(response.data['saved'], [])
        self.assertEqual(response.data['missed'], 1)
        self.assertFalse(FoodEntry.objects.exists())

    def test_unknown_external_id_never_sent_for_deletion(self):
        response = self.api.delete(
            f'/api/meals/fatsecret/999/?date={self.today.isoformat()}')
        self.assertNotEqual(response.status_code, 204)
        self.assertFalse(self.fs.posted)
