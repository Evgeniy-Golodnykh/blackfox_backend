"""Route each metric to one enabled provider, independent of the client."""
import base64
import hashlib
import hmac
import json
import time

from django.conf import settings
from django.db import connection, transaction
from django.http import HttpResponse
from django.utils.timezone import now
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from activity.models import DevicePolicy
from activity.sync import has_fatsecret
from programs.models import WhoopLink

GROUPS = {'cycles': ('energy', 'strain', 'steps'),
          'nights': ('sleep', 'recovery', 'hrv', 'resting', 'spo2',
                     'temperature', 'breathing'),
          'workouts': ('workouts',)}
CAPABILITIES = {'whoop': set(sum(GROUPS.values(), ())),
                'fatsecret': {'energy'},
                'garmin': {'steps', 'energy', 'sleep', 'workouts', 'hrv',
                           'resting'}}
_ready = False


def ready():
    global _ready
    if not _ready:
        _ready = DevicePolicy._meta.db_table in (
            connection.introspection.table_names())
    return _ready  # noqa: R504


def choices(user):
    if not ready():
        return {}
    return DevicePolicy.objects.filter(user=user).values_list(
        'choices', flat=True).first() or {}


def allow_fatsecret(user):
    source = choices(user).get('energy')
    if source:
        return source == 'fatsecret'
    return not WhoopLink.objects.filter(
        user=user, member__isnull=False).exists()


def selected(config, group):
    return [k for k in GROUPS[group]
            if config.get(k, 'whoop') == 'whoop']


def mark(user, group):
    if ready():
        p, _ = DevicePolicy.objects.select_for_update().get_or_create(
            user=user)
        p.synced[group] = now().isoformat()
        p.pending.pop(group, None)
        p.save(update_fields=['pending', 'synced'])


def options(user):
    # Register Garmin here only after a live grant can be verified.
    active = []
    if WhoopLink.objects.filter(user=user, member__isnull=False).exists():
        active.append('whoop')
    if has_fatsecret(user):
        active.append('fatsecret')
    metrics = set().union(*(CAPABILITIES[p] for p in active))
    return {k: [p for p in active if k in CAPABILITIES[p]] + ['off']
            for k in sorted(metrics)}


class Sources(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role != 'user' or not ready():
            return Response(status=403)
        p = DevicePolicy.objects.filter(user=request.user).first()
        allowed = options(request.user)
        saved = p.choices if p else {}
        values = {k: saved.get(k, v[0]) for k, v in allowed.items()}
        for k, value in values.items():
            if value not in allowed[k]:
                values[k] = 'off'
        return Response(dict(options=allowed, choices=values,
                             pending=p.pending if p else {},
                             synced=p.synced if p else {},
                             groups=[g for g in GROUPS
                                     if any(values.get(k) == 'whoop'
                                            for k in GROUPS[g])]))

    @transaction.atomic
    def post(self, request):
        user = request.user
        if user.role != 'user' or not ready():
            return Response(status=403)
        WhoopLink.objects.select_for_update().filter(user=user).first()
        data = request.data
        allowed = options(user)
        if not isinstance(data, dict) or not data or any(
                v not in allowed.get(k, []) for k, v in data.items()):
            return Response(status=400)
        p, _ = DevicePolicy.objects.select_for_update().get_or_create(
            user=user)
        p.choices.update(data)
        p.save(update_fields=['choices'])
        return self.get(request)


def valid(request):
    stamp = request.headers.get('X-WHOOP-Signature-Timestamp', '')
    secret = settings.WHOOP_CLIENT_SECRET
    if not secret or not stamp.isascii() or not stamp.isdigit():
        return False
    if len(stamp) != 13 or abs(time.time() * 1000 - int(stamp)) > 300000:
        return False
    digest = hmac.new(secret.encode(), stamp.encode() + request.body,
                      hashlib.sha256).digest()
    signature = request.headers.get('X-WHOOP-Signature', '')
    return hmac.compare_digest(base64.b64encode(digest), signature.encode())


@csrf_exempt
@require_POST
@transaction.atomic
def webhook(request):
    if not valid(request):
        return HttpResponse(status=401)
    try:
        event = json.loads(request.body)
        member = event['user_id']
        group = {'sleep.updated': 'nights', 'recovery.updated': 'nights',
                 'workout.updated': 'workouts'}.get(event['type'])
    except (ValueError, KeyError, TypeError):
        return HttpResponse(status=400)
    if type(member) is not int or not 0 < member < 2**63:
        return HttpResponse(status=400)
    link = WhoopLink.objects.select_for_update().filter(member=member).first()
    if group and link and ready():
        p, _ = DevicePolicy.objects.get_or_create(user=link.user)
        if selected(p.choices, group):
            p.pending[group] = True
            p.save(update_fields=['pending'])
    return HttpResponse(status=204)
