import shutil
import tempfile
from datetime import date
from io import BytesIO
from unittest import mock

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from rest_framework.test import APITestCase

from checkins.models import DailyCheckin, ProgressPhoto
from training.models import BodyStatsDiary

from .data import build, options
from .tests import TODAY, make_user

MEDIA = tempfile.mkdtemp()
OCT, DEC = date(2026, 10, 1), date(2026, 12, 1)


def jpeg():
    from PIL import Image

    out = BytesIO()
    Image.new('RGB', (9, 16), (90, 100, 110)).save(out, 'JPEG')
    return ContentFile(out.getvalue())


def photo(user, month, pose='front'):
    p = ProgressPhoto(user=user, month=month, pose=pose)
    p.image.save('p.jpg', jpeg(), save=True)
    return p


def checkin(user, day, weight):
    DailyCheckin.objects.create(user=user, date=day, weight=weight, sleep=4,
                                wellbeing=4, stress=2, hunger=3)


@override_settings(MEDIA_ROOT=MEDIA)
class PhotoPictureTests(TestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.user = make_user()
        photo(self.user, OCT)
        photo(self.user, DEC)
        photo(self.user, DEC, 'side')
        self.params = {'before': '2026-10-01', 'after': '2026-12-01'}

    def test_drop_in_weight_and_waist(self):
        checkin(self.user, date(2026, 10, 2), 70.4)
        checkin(self.user, date(2026, 12, 2), 67.3)
        BodyStatsDiary.objects.create(user=self.user, date=date(2026, 10, 3),
                                      waist=78)
        BodyStatsDiary.objects.create(user=self.user, date=date(2026, 12, 3),
                                      waist=73)
        data = build(self.user, 21, self.params, TODAY)
        self.assertEqual((data['weight'], data['waist']), (-3.1, -5))
        self.assertEqual((data['weightFrom'], data['weightTo']), (70.4, 67.3))
        self.assertEqual(data['period'], '2 месяца')
        self.assertEqual(data['before']['month'], 'Октябрь')
        self.assertEqual(data['after']['short'], 'Дек')
        self.assertTrue(data['before']['src'].startswith(
            'data:image/jpeg;base64,'))

    def test_a_gain_is_not_shown(self):
        checkin(self.user, date(2026, 10, 2), 67)
        checkin(self.user, date(2026, 12, 2), 68)
        data = build(self.user, 22, self.params, TODAY)
        self.assertIsNone(data['weight'])
        self.assertIsNone(data['weightFrom'])

    def test_months_either_way_and_missing_pose(self):
        reverse = {'before': '2026-12-01', 'after': '2026-10-01'}
        self.assertEqual(build(self.user, 21, reverse, TODAY)['before'][
            'month'], 'Октябрь')
        self.assertIsNone(build(self.user, 21, {**self.params,
                                                'pose': 'side'}, TODAY))
        for bad in ({**self.params, 'pose': 'top'},
                    {'before': '2026-10-01'},
                    {'before': '2026-10-01', 'after': '2026-10-15'}):
            with self.assertRaises(ValueError):
                build(self.user, 21, bad, TODAY)

    def test_options(self):
        months = options(self.user, TODAY)['photos']
        self.assertEqual([m['month'] for m in months],
                         ['2026-12-01', '2026-10-01'])
        self.assertEqual(months[0]['poses'], ['front', 'side'])
        self.assertEqual(months[1]['label'], 'Октябрь 2026')
        self.assertIsNone(options(make_user('ivan'), TODAY)['photos'])


@override_settings(MEDIA_ROOT=MEDIA)
@mock.patch('share.views.render', return_value=b'png')
@mock.patch('share.views.local_today', return_value=TODAY)
class PhotoPictureViewTests(APITestCase):

    def test_own_photos_only(self, _today, render):
        anna = make_user()
        photo(anna, OCT)
        photo(anna, DEC)
        url = ('/api/share/image/?variant=21&before=2026-10-01'
               '&after=2026-12-01&pose=front')
        self.client.force_authenticate(anna)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(render.call_args.args[0]['variant'], 21)
        self.client.force_authenticate(make_user('ivan'))
        self.assertEqual(self.client.get(url).status_code, 404)
