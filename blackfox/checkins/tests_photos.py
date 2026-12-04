import shutil
import tempfile
from datetime import date
from io import BytesIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from checkins.models import ProgressPhoto
from checkins.photos import reminder_message

User = get_user_model()
TODAY = date(2026, 12, 4)
MEDIA = tempfile.mkdtemp()


def jpeg(size=(40, 60)):
    from PIL import Image

    out = BytesIO()
    Image.new('RGB', size, (200, 100, 50)).save(out, 'JPEG')
    return SimpleUploadedFile('p.jpg', out.getvalue(),
                              content_type='image/jpeg')


def make_user(username, role=User.Roles.USER):
    return User.objects.create_user(
        username=username, email=f'{username}@example.com',
        password='Str0ng-pass-1', gender=User.Gender.FEMALE, role=role,
    )


@override_settings(MEDIA_ROOT=MEDIA)
@mock.patch('course.progress.local_today', return_value=TODAY)
class ProgressPhotoApiTests(TestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.anna = make_user('anna')
        self.api = APIClient()
        self.api.force_authenticate(self.anna)

    def upload(self, pose='front', image=None):
        return self.api.post('/api/progress-photos/',
                             {'pose': pose, 'image': image or jpeg()},
                             format='multipart')

    def test_empty_month(self, _today):
        data = self.api.get('/api/progress-photos/').json()
        self.assertEqual(data['current'], '2026-12-01')
        self.assertEqual(data['gender'], 'female')
        self.assertTrue(data['own'])
        self.assertEqual(data['months'][0]['label'], 'Декабрь 2026')
        self.assertEqual(data['months'][0]['photos'], {})

    def test_upload_replace_and_view(self, _today):
        self.assertEqual(self.upload().status_code, 201)
        first = ProgressPhoto.objects.get()
        response = self.upload(image=jpeg((4000, 3000)))
        self.assertEqual(response.status_code, 201)
        photo = ProgressPhoto.objects.get()  # replaced, still one
        self.assertNotEqual(photo.pk, first.pk)
        self.assertTrue(photo.image.name.startswith('progress/'))

        url = response.json()['months'][0]['photos']['front']['url']
        image = APIClient().get(url)  # no login: the signed link is enough
        self.assertEqual(image.status_code, 200)
        from PIL import Image
        stored = Image.open(BytesIO(b''.join(image.streaming_content)))
        self.assertEqual(max(stored.size), 1600)

    def test_bad_link(self, _today):
        self.upload()
        photo = ProgressPhoto.objects.get()
        self.assertEqual(APIClient().get(
            f'/api/progress-photos/{photo.pk}/image/?s=nope').status_code, 404)
        self.assertEqual(APIClient().get(
            f'/api/progress-photos/{photo.pk}/image/').status_code, 404)

    def test_bad_pose_and_not_a_picture(self, _today):
        self.assertEqual(self.upload(pose='top').status_code, 400)
        junk = SimpleUploadedFile('p.jpg', b'not an image')
        self.assertEqual(self.upload(image=junk).status_code, 400)

    def test_delete_own_only(self, _today):
        self.upload()
        photo = ProgressPhoto.objects.get()
        other = APIClient()
        other.force_authenticate(make_user('ivan'))
        self.assertEqual(other.delete(
            f'/api/progress-photos/{photo.pk}/').status_code, 404)
        self.assertEqual(self.api.delete(
            f'/api/progress-photos/{photo.pk}/').status_code, 204)
        self.assertFalse(ProgressPhoto.objects.exists())

    def test_coach_sees_client_stranger_does_not(self, _today):
        from coaching.models import CoachClient

        self.upload()
        coach = make_user('coach', User.Roles.COACH)
        CoachClient.objects.create(coach=coach, client=self.anna)
        api = APIClient()
        api.force_authenticate(coach)
        data = api.get('/api/progress-photos/?user=anna').json()
        self.assertFalse(data['own'])
        self.assertIn('front', data['months'][0]['photos'])
        self.assertEqual(api.post('/api/progress-photos/',
                                  {'pose': 'front', 'image': jpeg()},
                                  format='multipart').status_code, 403)

        api.force_authenticate(make_user('ivan'))
        self.assertEqual(api.get(
            '/api/progress-photos/?user=anna').status_code, 403)


class ReminderTests(TestCase):

    def test_only_clients_with_a_plan_and_no_photos(self):
        from tgbot.tests_notifications import make_client

        user = make_client('anna')
        first = date(2026, 12, 1)
        message = reminder_message(user, first)
        self.assertTrue(message.text.startswith('📸 Декабрь'))
        ProgressPhoto.objects.create(user=user, month=first, pose='front',
                                     image='progress/x.jpg')
        self.assertIsNone(reminder_message(user, first))
        self.assertIsNone(reminder_message(make_user('ivan'), first))


@override_settings(TELEGRAM_REPORT_CARDS=False)
@mock.patch('tgbot.scheduler.time.sleep')
@mock.patch('tgbot.scheduler.refresh_diary')
@mock.patch('tgbot.scheduler.send_message')
class ReminderScheduleTests(TestCase):

    def setUp(self):
        from tgbot.models import TelegramAccount
        from tgbot.tests_notifications import make_client

        self.user = make_client('anna')
        TelegramAccount.objects.create(user=self.user, telegram_id=888)

    def photo_texts(self, send):
        return [c.args[1] for c in send.call_args_list
                if c.args[1].startswith('📸')]

    def test_on_the_first_once(self, send, *_):
        from tgbot import scheduler
        from tgbot.telegram_api import SENT
        from tgbot.tests_notifications import moscow

        send.return_value = SENT
        first = date(2026, 12, 1)
        scheduler.run(moscow(first, '10:50'), refresh=False)
        self.assertFalse(self.photo_texts(send))
        scheduler.run(moscow(first, '11:05'), refresh=False)
        scheduler.run(moscow(first, '11:20'), refresh=False)
        self.assertEqual(len(self.photo_texts(send)), 1)
        scheduler.run(moscow(date(2026, 12, 2), '11:05'), refresh=False)
        self.assertEqual(len(self.photo_texts(send)), 1)

    def test_off_with_the_reminders(self, send, *_):
        from tgbot import scheduler
        from tgbot.models import NotificationSettings
        from tgbot.telegram_api import SENT
        from tgbot.tests_notifications import moscow

        send.return_value = SENT
        NotificationSettings.objects.create(user=self.user, reminders=False)
        scheduler.run(moscow(date(2026, 12, 1), '11:05'), refresh=False)
        self.assertFalse(self.photo_texts(send))
