"""WHOOP OAuth. Only the authenticated device owner can initiate a grant."""
import base64
import hashlib
import json
import secrets
from datetime import timedelta
from urllib.parse import urlencode

import requests
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.utils.crypto import salted_hmac
from django.utils.timezone import now
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from rest_framework.response import Response

from programs.models import WhoopLink

HOST = 'https://api.prod.whoop.com'
SCOPES = 'read:workout read:cycles read:recovery read:sleep offline'
CALLBACK = 'https://www.blackfoxnutrition.ru/api/integrations/whoop/callback/'


def enabled():
    return bool(settings.WHOOP_CLIENT_ID and settings.WHOOP_CLIENT_SECRET
                and settings.SECRET_KEY not in ('', 'NO_SECRET'))


def cipher():
    key = salted_hmac('bfn.whoop.v1', 'tokens', algorithm='sha256').digest()
    return Fernet(base64.urlsafe_b64encode(key))


def status(user):
    if not enabled():
        return Response({'enabled': False})
    link = WhoopLink.objects.filter(user=user).first()
    result = link.outcome if link else ''
    if result == 'pending' and link.deadline <= now():
        result = 'timeout'
    return Response(dict(enabled=True, live=True, outcome=result,
                         connected=bool(link and link.member)))


class WhoopError(Exception):
    pass


def remote(method, path, token=None, data=None):
    headers = {'Authorization': 'Bearer ' + token} if token else {}
    try:
        r = requests.request(method, HOST + path, headers=headers, data=data,
                             allow_redirects=False, timeout=(3, 6))
        if r.status_code == 401:
            raise WhoopError('expired')
        if r.status_code == 400 and r.json().get('error') == 'invalid_grant':
            raise WhoopError('expired')
        if not 200 <= r.status_code < 300:
            raise WhoopError('unavailable')
        return {} if method == 'DELETE' else r.json()
    except (requests.RequestException, ValueError, AttributeError):
        raise WhoopError('unavailable') from None


def grant(link, **fields):
    data = remote('POST', '/oauth/oauth2/token', data=dict(
        client_id=settings.WHOOP_CLIENT_ID,
        client_secret=settings.WHOOP_CLIENT_SECRET, **fields))
    if not isinstance(data, dict):
        raise WhoopError('unavailable')
    access, refresh = data.get('access_token'), data.get('refresh_token')
    ttl = data.get('expires_in')
    if not all(isinstance(t, str) and t for t in (access, refresh)):
        raise WhoopError('permissions')
    if type(ttl) is not int or not 0 < ttl <= 31536000:
        raise WhoopError('unavailable')
    if 'code' in fields and 'scope' in data:
        if not set(SCOPES.split()) <= set(str(data['scope']).split()):
            raise WhoopError('permissions')
    pair = json.dumps([access, refresh]).encode()
    link.tokens = cipher().encrypt(pair).decode()
    link.expires = now() + timedelta(seconds=ttl)
    return access


def member(access):
    data = remote('GET', '/developer/v2/cycle?limit=1', access)
    try:
        uid = data['records'][0]['user_id']
    except (IndexError, TypeError, KeyError):
        raise WhoopError('no_cycle') from None
    if type(uid) is not int or not 0 < uid < 2**63:
        raise WhoopError('no_cycle')
    return uid


def access_token(link, force=False):
    # Caller holds the row lock until the rotated pair is persisted.
    try:
        access, refresh = json.loads(cipher().decrypt(link.tokens.encode()))
    except InvalidToken:
        raise WhoopError('expired') from None
    if force or link.expires <= now() + timedelta(seconds=60):
        access = grant(link, grant_type='refresh_token',
                       refresh_token=refresh, scope='offline')
        link.save(update_fields=['tokens', 'expires'])
    return access  # noqa: R504


def begin(link):
    state = secrets.token_urlsafe(6)
    link.nonce = hashlib.sha256(state.encode()).hexdigest()
    link.deadline = now() + timedelta(minutes=10)
    link.outcome = 'pending'
    link.save()
    url = HOST + '/oauth/oauth2/auth?' + urlencode(dict(
        client_id=settings.WHOOP_CLIENT_ID, response_type='code',
        redirect_uri=CALLBACK, state=state, scope=SCOPES))
    return Response({'url': url}, headers={'Cache-Control': 'no-store'})


def check(link, action):
    token = access_token(link)
    for attempt in range(2):
        try:
            if action == 'disconnect':
                remote('DELETE', '/developer/v2/user/access', token)
                link.delete()
                return
            if member(token) != link.member:
                raise WhoopError('conflict')
            link.outcome = 'verified'
            link.save()
            return
        except WhoopError as exc:
            if attempt or str(exc) != 'expired':
                raise
            token = access_token(link, force=True)


@transaction.atomic
def update(user, data):
    if not enabled() or data.get('source') != 'whoop':
        return Response(status=403)
    action = data.get('action')
    link, _ = WhoopLink.objects.select_for_update().get_or_create(user=user)
    if action == 'connect':
        return begin(link)
    link.nonce = None
    link.outcome = ''
    link.save()
    if action == 'cancel':
        return status(user)
    if action not in ('disconnect', 'verify') or not link.member:
        return Response(status=400)
    try:
        check(link, action)
    except WhoopError as exc:
        link.outcome = str(exc)
        link.save(update_fields=['outcome'])
    return status(user)


def finish(link, query):
    if link.deadline <= now():
        return 'timeout'
    if query.get('error') or not query.get('code'):
        return 'denied'
    try:
        access = grant(link, grant_type='authorization_code',
                       code=query['code'], redirect_uri=CALLBACK)
        uid = member(access)
        if link.member and uid != link.member:
            return 'conflict'
        link.member = uid
        with transaction.atomic():
            link.save(update_fields=['member', 'tokens', 'expires'])
        return 'connected'
    except IntegrityError:
        return 'conflict'
    except WhoopError as exc:
        return str(exc)


@never_cache
@require_GET
@transaction.atomic
def callback(request):
    state = request.GET.get('state', '')
    digest = hashlib.sha256(state.encode()).hexdigest()
    link = WhoopLink.objects.select_for_update().filter(
        nonce=digest, user__role='user', user__is_active=True).first()
    if not enabled() or not link:
        return HttpResponse('Invalid or expired state', status=400)
    link.outcome = finish(link, request.GET)
    link.nonce = None
    link.save(update_fields=['outcome', 'nonce'])
    title = ('WHOOP подключён' if link.outcome == 'connected'
             else 'Подключение не завершено')
    response = HttpResponse(
        '<meta charset=utf-8><meta name=viewport content="width=device-width">'
        '<body style="background:#141c29;color:white;text-align:center;'
        'font:18px system-ui;padding:15vh 16px"><h2>' + title
        + '</h2>Вернитесь в настройки BFN.<p><a style="color:#9bcfff" '
        'href="/settings">Открыть BFN</a></p></body>')
    response['Referrer-Policy'] = 'no-referrer'
    return response
