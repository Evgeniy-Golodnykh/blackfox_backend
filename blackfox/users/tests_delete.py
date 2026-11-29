from django.utils import timezone
from rest_framework.test import APITestCase

from coaching.tests import User, make, project_for
from questionnaire.models import Questionnaire


class DeleteOwnAccountTests(APITestCase):
    """A client deletes their own account from Settings; a coach's or an
    admin's account can't be deleted this way."""

    def test_client_deletes_self_with_their_data(self):
        anna = make('anna')
        project_for(anna, make('fox', User.Roles.COACH))
        Questionnaire.objects.create(user=anna, version=2,
                                     answers={'full_name': 'Анна'},
                                     consent_at=timezone.now())
        self.client.force_authenticate(anna)
        response = self.client.delete('/api/users/me/')
        self.assertEqual(response.status_code, 204, response.content)
        self.assertFalse(User.objects.filter(username='anna').exists())
        self.assertFalse(Questionnaire.objects.exists())

    def test_coach_and_admin_cannot(self):
        for name, role in (('fox', User.Roles.COACH),
                           ('boss', User.Roles.ADMIN)):
            user = make(name, role)
            self.client.force_authenticate(user)
            response = self.client.delete('/api/users/me/')
            self.assertEqual(response.status_code, 403)
            self.assertTrue(User.objects.filter(username=name).exists())

    def test_someone_else_still_only_by_admin(self):
        anna = make('anna')
        ivan = make('ivan')
        self.client.force_authenticate(anna)
        response = self.client.delete(f'/api/users/{ivan.pk}/')
        self.assertIn(response.status_code, (403, 404))
        self.assertTrue(User.objects.filter(username='ivan').exists())
