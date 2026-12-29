"""The clients panel — one row a client, the same for a coach and the
admin: the week in the norm, the weight over a week, when the food was
last written and from where, the goal, the signals; and for a personal
training client, how their workouts go and how far they are written.

A coach sees the food and the weight only of the clients whose nutrition
they lead; of one they only train, just the workouts."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Max
from django.utils import timezone

WEEK = 7
LAST_FOOD_DAYS = 60
LATEST_WEIGHT_DAYS = 30
RUNWAY_DAYS = 3  # «Расписано на 2 дня» shows this many days ahead


def name_of(user):
    return ' '.join(p for p in (user.first_name, user.last_name) if p)


def week_of(diary, today):
    """The last seven whole days, oldest first: 'norm', 'off' or 'none'."""

    from tgbot.digest import has_food, in_norm

    days = []
    for i in range(WEEK, 0, -1):
        entry = diary.get(today - timedelta(days=i))
        if not has_food(entry):
            days.append('none')
        else:
            days.append('norm' if in_norm(entry) else 'off')
    return days


def mean(values):
    return sum(values) / len(values) if values else None


def weight_week(weights, today):
    """This week's average against the one before, to 0.1 kg; None
    without weigh-ins in both."""

    now = mean([w for d, w in weights.items()
                if today - timedelta(days=WEEK) < d <= today])
    before = mean([w for d, w in weights.items()
                   if today - timedelta(days=2 * WEEK) < d
                   <= today - timedelta(days=WEEK)])
    if now is None or before is None:
        return None
    return round(now - before, 1)


def food_of(user, project, today):
    from tgbot.digest import diary_by_date, weights_by_date
    from training.goals import goal_of
    from training.models import FoodDiary

    diary = diary_by_date(user, today - timedelta(days=WEEK), today)
    last_food = FoodDiary.objects.filter(
        user=user, date__gte=today - timedelta(days=LAST_FOOD_DAYS),
        date__lte=today, calories_actual__gt=0,
    ).aggregate(last=Max('date'))['last']
    weights = weights_by_date(
        user, today - timedelta(days=LATEST_WEIGHT_DAYS), today)
    current = weights[max(weights)] if weights else None
    target = project.target_weight if project else None
    linked = bool(user.fatsecret_token and user.fatsecret_secret)
    return {
        'week': week_of(diary, today),
        'weight_week': weight_week(weights, today),
        'last_food': last_food,
        'source': 'fatsecret' if linked else ('manual' if last_food
                                              else None),
        'goal': ({'target': target,
                  'left': (round(current - target, 1)
                           if current is not None and target else None),
                  'kind': goal_of(project)}
                 if project else None),
    }


def personal_of(personal, sessions, own, today):
    """The workouts of a personal program for the coach's list."""

    from programs.access import day_date
    from programs.load import dots_of, monday, signals
    from programs.personal import enrollment_for

    program = personal.program
    mine = [s for s in sessions if s[1].program_id == program.pk]
    enrollment = enrollment_for(personal)
    last = program.days.aggregate(last=Max('day'))['last']
    until = day_date(enrollment, last) if last else None
    dots = dots_of(mine, [], today)
    now = signals(sessions, own, today)
    start = monday(today)
    week = []
    for i in range(WEEK):
        on = start + timedelta(days=i)
        logs = [(block, log) for d, block, log in mine if d == on]
        if not logs:
            week.append('rest')
        elif any(log for _, log in logs):
            week.append('done')
        elif all(block.reported_skip for block, _ in logs):
            week.append('missed')
        else:
            week.append('ahead' if on >= today else 'unreported')
    tolerance = signals(mine, [], today)['tolerance']
    return {
        'slug': program.slug,
        'until': until,
        'done': sum(sum(w) for w in dots),
        'planned': sum(len(w) for w in dots),
        'change': now['change'],
        'feel': tolerance['state'] if tolerance else None,
        'week': week,
    }


def runway_reasons(personal_row, today):
    """«Расписано на 2 дня»: the coach should write the next block."""

    from coaching.attention import URGENT, reason
    from tgbot.digest import days_word

    if personal_row is None:
        return []
    until = personal_row['until']
    if until is None:
        return [reason('runway', 'Тренировки не расписаны', URGENT)]
    left = (until - today).days
    if left >= RUNWAY_DAYS:
        return []
    if left <= 0:
        text = ('Расписано до сегодня' if left == 0
                else 'Тренировки кончились')
    else:
        text = f'Расписано на {left} {days_word(left)}'
    return [reason('runway', text, URGENT)]


def panel_rows(viewer, now=None):
    """The rows the viewer may see: the admin — every client; a coach —
    the clients they lead (food) and those they train (workouts)."""

    from coaching.access import coached_ids
    from coaching.attention import reasons_for
    from coaching.models import CoachClient
    from programs.load import own_by_user, sessions_by_user
    from programs.models import PersonalProgram
    from questionnaire.models import Questionnaire
    from training.models import Project

    users = get_user_model().objects
    now = now or timezone.now()
    today = timezone.localdate(now)
    admin = bool(getattr(viewer, 'is_admin', False))
    personals = PersonalProgram.objects.select_related(
        'program', 'program__schedule').filter(
        status=PersonalProgram.Status.ACTIVE)
    if admin:
        food_ids = set(users.filter(role='user').values_list('pk', flat=True))
    else:
        food_ids = coached_ids(viewer)
        personals = personals.filter(coach=viewer)
    personal = {p.client_id: p for p in personals}
    ids = food_ids | set(personal)

    projects = {p.user_id: p for p in Project.objects.select_related(
        'coach').filter(user_id__in=ids)}
    links = {c.client_id: c for c in CoachClient.objects.select_related(
        'coach').filter(client_id__in=ids)}
    questionnaires = dict(Questionnaire.objects.filter(
        user_id__in=ids).order_by('created_at').values_list('user_id', 'id'))
    sessions, own = sessions_by_user(ids, today), own_by_user(ids, today)

    rows = []
    for user in users.filter(pk__in=ids):
        project = projects.get(user.pk)
        link = links.get(user.pk)
        food = user.pk in food_ids
        coach = (project.coach if project and project.coach_id
                 else link.coach if link else None)
        train = (personal_of(personal[user.pk], sessions[user.pk],
                             own[user.pk], today)
                 if user.pk in personal else None)
        reasons = []
        if user.is_active:
            reasons = reasons_for(
                user, project, link.joined_at if link else None,
                sessions[user.pk], own[user.pk], now, today, food=food,
                viewer=viewer)
            if train is not None:
                reasons = runway_reasons(train, today) + reasons
        row = {
            'id': user.pk,
            'username': user.username,
            'first_name': user.first_name,
            'last_name': user.last_name,
            'gender': user.gender,
            'is_active': user.is_active,
            'status': 'active' if project else 'waiting',
            'joined_at': (link.joined_at.isoformat()
                          if link and link.joined_at else None),
            'questionnaire': questionnaires.get(user.pk),
            'coach': ({'username': coach.username,
                       'name': name_of(coach) or coach.username}
                      if coach else None),
            'food': food_of(user, project, today) if food else None,
            'personal': train,
            'reasons': reasons,
        }
        rows.append(row)
    rows.sort(key=lambda r: (
        -sum(x['severity'] for x in r['reasons']),
        r['status'] != 'waiting',
        (r['first_name'] or r['username']).lower()))
    return rows
