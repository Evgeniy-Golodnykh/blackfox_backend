from datetime import timedelta
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import requests
from django.test import TestCase, override_settings
from django.utils.timezone import now
from rest_framework.test import APIClient

from programs.models import WhoopLink
from programs.tests import make
from programs.whoop import CALLBACK, SCOPES


def reply(data, code=200):
    response = Mock(status_code=code)
    response.json.return_value = data
    return response


def pair(refresh='refresh-secret'):
    return reply(dict(access_token='access-secret', expires_in=3600,
                      refresh_token=refresh, scope=SCOPES))


def cycle(uid=200):
    return reply(dict(records=[dict(user_id=uid)]))


@override_settings(WHOOP_CLIENT_ID='demo', WHOOP_CLIENT_SECRET='demo-key')
class OAuthTests(TestCase):
    url = '/api/users/me/devices/'

    def setUp(self):
        self.api = APIClient()
        self.user = make('runner')
        self.api.force_authenticate(self.user)
        client = patch('programs.whoop.requests.request')
        self.http = client.start()
        self.addCleanup(client.stop)

    def send(self, action):
        return self.api.post(self.url, dict(action=action, source='whoop'),
                             format='json')

    def start(self):
        url = self.send('connect').data['url']
        args = parse_qs(urlsplit(url).query)
        self.assertEqual(args['scope'], [SCOPES])
        self.assertEqual(args['redirect_uri'], [CALLBACK])
        self.assertNotIn('demo-key', url)
        state = args['state'][0]
        self.assertEqual(len(state), 8)
        return state

    def finish(self, state, **kwargs):
        return self.client.get(urlsplit(CALLBACK).path,
                               dict(state=state, **kwargs))

    def link(self):
        self.http.side_effect = [pair(), cycle()]
        state = self.start()
        self.assertEqual(self.finish(state, code='abc').status_code, 200)
        self.assertEqual(self.finish(state, code='abc').status_code, 400)
        link = WhoopLink.objects.get(user=self.user)
        self.assertEqual(link.member, 200)
        self.assertNotIn('access-secret', link.tokens)
        self.assertNotIn('refresh-secret', link.tokens)
        self.assertNotIn('secret', str(self.api.get(self.url).data))
        return link

    def test_denial_cancel_and_expiry(self):
        state = self.start()
        self.assertEqual(self.finish('invalid').status_code, 400)
        self.finish(state, error='access_denied')
        self.assertEqual(self.api.get(self.url).data['outcome'], 'denied')
        old = self.start()
        state = self.start()
        self.assertEqual(self.finish(old).status_code, 400)
        self.send('cancel')
        self.assertEqual(self.finish(state).status_code, 400)
        state = self.start()
        WhoopLink.objects.update(deadline=now() - timedelta(seconds=1))
        self.finish(state, code='abc')
        self.assertEqual(self.api.get(self.url).data['outcome'], 'timeout')
        self.http.assert_not_called()

    def test_roles(self):
        self.api.force_authenticate(None)
        self.assertIn(self.send('connect').status_code, (401, 403))
        for role in ['coach', 'admin']:
            self.user.role = role
            self.api.force_authenticate(self.user)
            self.assertEqual(self.send('connect').status_code, 403)

    def test_conflict(self):
        link = self.link()
        self.api.force_authenticate(make('other'))
        self.http.side_effect = [pair(), cycle()]
        self.finish(self.start(), code='other')
        self.assertEqual(self.api.get(self.url).data['outcome'], 'conflict')
        self.assertFalse(self.api.get(self.url).data['connected'])
        link.refresh_from_db()
        self.assertEqual(link.member, 200)

    def test_errors(self):
        for result, reason in [
                ([requests.Timeout()], 'unavailable'),
                ([reply({}, 429)], 'unavailable'),
                ([reply({}, 500)], 'unavailable'),
                ([reply({'error': 'invalid_grant'}, 400)], 'expired'),
                ([pair('')], 'permissions'),
                ([pair(), reply({'records': []})], 'no_cycle')]:
            self.http.side_effect = result
            self.finish(self.start(), code='abc')
            self.assertEqual(self.api.get(self.url).data['outcome'], reason)
            self.assertFalse(self.api.get(self.url).data['connected'])

    def test_refresh(self):
        link = self.link()
        self.http.side_effect = [reply({}, 401), pair('new'), cycle()]
        self.assertEqual(self.send('verify').data['outcome'], 'verified')
        link.refresh_from_db()
        link.expires = now()
        link.save()
        self.http.side_effect = [pair('next'), cycle()]
        self.assertEqual(self.send('verify').data['outcome'], 'verified')
        body = self.http.call_args_list[-2].kwargs['data']
        self.assertEqual(body['refresh_token'], 'new')

    def test_revoke(self):
        self.link()
        self.http.side_effect = [requests.Timeout(), reply({}, 204)]
        self.assertTrue(self.send('disconnect').data['connected'])
        self.assertFalse(self.send('disconnect').data['connected'])
        self.assertFalse(WhoopLink.objects.exists())
