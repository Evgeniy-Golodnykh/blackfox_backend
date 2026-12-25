"""Client connections. The fixture adapter is opt-in for isolated local DBs."""
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils.timezone import now
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from programs import whoop
from programs.devices import confirm, ingest

SOURCES = ('whoop', 'garmin')


def demo_session(user, source):
    start = datetime(2025, 1, 3, 4, 30, tzinfo=timezone.utc)
    if source == 'whoop':
        row = dict(id='demo-run', start=start.isoformat(),
                   end=(start + timedelta(minutes=45)).isoformat(),
                   sport_name='running', score_state='SCORED',
                   score=dict(distance_meter=8100, average_heart_rate=148))
    else:
        row = dict(activityId='demo-run', activityType='RUNNING',
                   startTimeInSeconds=start.timestamp(),
                   durationInSeconds=2702, distanceInMeters=8120,
                   averageHeartRateInBeatsPerMinute=149)
    return ingest(user, source, row)[0]


class Connections(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role != 'user':
            return Response(status=403)
        if not getattr(settings, 'DEVICE_DEMO', False):
            return whoop.status(request.user)
        key = 'connect-demo:%s' % request.user.pk
        return Response(cache.get(key) or dict(
            enabled=True, devices={}, primary='whoop', review=False))

    @transaction.atomic
    def post(self, request):
        user = request.user
        if not isinstance(request.data, dict):
            return Response(status=400)
        if user.role == 'user' and not getattr(settings, 'DEVICE_DEMO', False):
            return whoop.update(user, request.data)
        if user.role != 'user':
            return Response(status=403)
        type(user).objects.select_for_update().get(pk=user.pk)
        state = self.get(request).data
        source = request.data.get('source')
        action = request.data.get('action')
        if source not in SOURCES:
            return Response(status=400)
        return self.apply(user, source, action, state)

    def apply(self, user, source, action, state):
        devices = state['devices']
        if action == 'connect' or (action == 'sync' and source in devices
                                   and not devices[source]['expired']):
            session = demo_session(user, source)
            devices[source] = dict(
                updated=now().isoformat(), expired=False,
                meters=session.metrics['distance_m'],
                hr=session.metrics['avg_hr'],
                start=session.started.isoformat(),
                seconds=int((session.ended - session.started).total_seconds()),
                zones=([5, 12, 18, 8, 2] if source == 'whoop'
                       else [4, 13, 17, 9, 2]))
            if len(devices) == 1:
                state['primary'] = source
            state['review'] = len(devices) == 2 and not session.reviewed_at
            cache.set('connect-demo:%s' % user.pk, state, None)
            return Response(state)
        if source not in devices:
            return Response(status=409)
        if action == 'disconnect':
            del devices[source]
            state.update(primary=next(iter(devices), 'whoop'), review=False)
        elif action == 'primary':
            state['primary'] = source
        elif action == 'expire':
            devices[source]['expired'] = True
        elif action in ('one', 'both') and state['review']:
            if not self.resolve(user, source, action):
                return Response(status=409)
            state['review'] = False
        else:
            return Response(status=400)
        cache.set('connect-demo:%s' % user.pk, state, None)
        return Response(state)

    @staticmethod
    def resolve(user, source, action):
        first, second = [demo_session(user, s) for s in
                         [source, next(s for s in SOURCES if s != source)]]
        if first.reviewed_at or second.reviewed_at:
            return False
        # Never silently acknowledge unrelated diary entries.
        try:
            entry = confirm(user, first.pk, separate=True, reviewed_ids={
                'devices': [second.pk], 'own': [], 'logs': []})
            if action == 'both':
                confirm(user, second.pk, separate=True, reviewed_ids={
                    'devices': [first.pk], 'own': [entry.own_id],
                    'logs': []})
            else:
                confirm(user, second.pk, own_id=entry.own_id)
        except ValueError:
            transaction.set_rollback(True)
            return False
        return True
