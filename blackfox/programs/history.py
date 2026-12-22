"""Every workout a person has done, for the app's achievements: the
programs' workouts and one's own, since the beginning. Dates, kinds and
minutes only — no results or notes."""

from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import target_user
from programs.models import OwnWorkout, WorkoutLog

# A program's direction in the words of one's own workouts. The first
# programs have no description: their slug is the direction.
SPORTS = {'running': 'run', 'hyrox': 'hyrox', 'crossfit': 'crossfit',
          'functional': 'functional'}


def history(user):
    """[{date, sport, minutes}], the oldest first. `sport` — a kind of
    OwnWorkout or None; `minutes` — None when nobody wrote them."""

    rows = [{
        'date': on, 'sport': SPORTS.get(sport or slug),
        'minutes': actual or minutes,
    } for on, sport, slug, minutes, actual in WorkoutLog.objects.filter(
        user=user,
    ).values_list('done_on', 'day__program__info__sport',
                  'day__program__slug', 'day__minutes', 'actual_minutes')]
    rows += [{
        'date': on, 'minutes': minutes,
        'sport': None if kind == OwnWorkout.Kind.OTHER else kind,
    } for on, kind, minutes in OwnWorkout.objects.filter(
        user=user, done=True).values_list('done_on', 'kind', 'minutes')]
    return sorted(rows, key=lambda row: row['date'])


class HistoryView(APIView):
    """GET /api/training/history/ — one's own; `?user=<username>` — a
    client's, for their coach or an admin."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        return Response({'workouts': history(target_user(request))})
