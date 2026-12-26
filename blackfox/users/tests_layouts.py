from django.test import TestCase
from rest_framework.test import APIClient

from users.models import User
from users.layouts import CARDS


class LayoutTests(TestCase):
    url = '/api/users/me/layouts/'

    def test_isolation_validation_and_update(self):
        api = APIClient()
        self.assertIn(api.get(self.url).status_code, [401, 403])
        a, b = [User.objects.create_user(username=n, email=n + '@example.com',
                                         gender='female') for n in ('a', 'b')]
        api.force_authenticate(a)
        for screen, keys in CARDS.items():
            cards = [dict(id=k, mode='compact') for k in keys.split()]
            data = dict(cards=cards, screen=screen)
            result = api.put(self.url, data, format='json')
            self.assertEqual(result.status_code, 200)
            cards.reverse()
            result = api.put(self.url, data, format='json')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(api.get(self.url).data[screen], cards)
            hidden = [dict(id=c['id'], mode='hidden') for c in cards]
            for invalid in [cards[:-1], cards + cards, hidden]:
                self.assertEqual(api.put(self.url, dict(data, cards=invalid),
                                         format='json').status_code, 400)
        self.assertEqual(len(api.get(self.url).data), 3)
        api.force_authenticate(b)
        self.assertEqual(api.get(self.url).data, {})
