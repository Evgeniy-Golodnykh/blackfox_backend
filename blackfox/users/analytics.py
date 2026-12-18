"""The admin's dashboard: a handful of numbers that show where clients are
lost and whether the tools work. Computed from the existing data on each
request (no tables of its own); fine for hundreds of clients."""

from datetime import timedelta
from statistics import median

from django.contrib.auth import get_user_model
from django.db.models import Count
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdmin

User = get_user_model()

RETENTION_WINDOW = 7  # «still logging»: food or a check-in within a week
TREND_WEEKS = 12      # «Активные клиенты по неделям»
WAITING_LONG = timedelta(hours=24)  # a client waits for a plan too long


def share(part, whole):
    return round(part / whole * 100) if whole else None


def activity_days(user_ids, since, until):
    """{user_id: set(dates)} with food or a check-in in [since, until]."""

    from checkins.models import DailyCheckin
    from training.models import FoodDiary

    days = {}
    for uid, day in FoodDiary.objects.filter(
            user_id__in=user_ids, date__gte=since, date__lte=until,
            calories_actual__gt=0).values_list('user_id', 'date'):
        days.setdefault(uid, set()).add(day)
    for uid, day in DailyCheckin.objects.filter(
            user_id__in=user_ids, date__gte=since,
            date__lte=until).values_list('user_id', 'date'):
        days.setdefault(uid, set()).add(day)
    return days


def retention(clients, offset, today, period):
    """Of the clients who signed up in the period (and have been around
    `offset` + a week), the share active in the week starting `offset`
    days after sign-up."""

    cohort = [u for u in clients
              if timezone.localdate(u.date_joined) >= today - timedelta(
                  days=period + offset + RETENTION_WINDOW)
              and timezone.localdate(u.date_joined)
              <= today - timedelta(days=offset + RETENTION_WINDOW)]
    if not cohort:
        return {'percent': None, 'cohort': 0}
    earliest = min(timezone.localdate(u.date_joined) for u in cohort)
    days = activity_days([u.pk for u in cohort],
                         earliest + timedelta(days=offset), today)
    kept = 0
    for user in cohort:
        start = timezone.localdate(user.date_joined) + timedelta(days=offset)
        window = {start + timedelta(days=i)
                  for i in range(RETENTION_WINDOW)}
        if days.get(user.pk, set()) & window:
            kept += 1
    return {'percent': share(kept, len(cohort)), 'cohort': len(cohort)}


def clients_block(clients, with_plan, joined_ids, since, now=None):
    from coaching.models import CoachClient

    waiting = [u for u in clients
               if u.pk in joined_ids and u.pk not in with_plan]
    long_ago = (now or timezone.now()) - WAITING_LONG
    waiting_long = CoachClient.objects.filter(
        client_id__in=[u.pk for u in waiting],
        joined_at__lte=long_ago).count()
    return {
        'waiting_long': waiting_long,
        'total': len(clients),
        'active': len(with_plan),
        'waiting': len(waiting),
        'new': sum(1 for u in clients if u.date_joined >= since),
    }


def week_logging(planned, today):
    """(food days a week on average, % who logged any) for the week
    ending `today`."""

    from training.models import FoodDiary

    week_ago = today - timedelta(days=6)
    food_days = {}
    for uid, day in FoodDiary.objects.filter(
            user_id__in=planned, date__gte=week_ago, date__lte=today,
            calories_actual__gt=0).values_list('user_id', 'date'):
        food_days.setdefault(uid, set()).add(day)
    logging = [len(food_days.get(uid, ())) for uid in planned]
    return ((round(sum(logging) / len(logging), 1) if logging else None),
            share(sum(1 for n in logging if n), len(planned)))


def engagement_block(clients, with_plan, today, period):
    planned = [u.pk for u in clients if u.pk in with_plan]
    food, active = week_logging(planned, today)
    # The same a period ago — for «+6 % к прошлым 30 дням».
    before = today - timedelta(days=period)
    food_then, active_then = week_logging(planned, before)
    return {
        'food_days_per_week': food,
        'active_week_percent': active,
        'retention_7': retention(clients, 7, today, period),
        'retention_30': retention(clients, 30, today, period),
        'previous': {
            'food_days_per_week': food_then,
            'active_week_percent': active_then,
            'retention_7': retention(clients, 7, before, period)['percent'],
            'retention_30': retention(clients, 30, before,
                                      period)['percent'],
        },
    }


def weeks_block(clients, today):
    """The last TREND_WEEKS weeks, Monday first: clients who logged food
    that week and clients who signed up."""

    from training.models import FoodDiary

    monday = today - timedelta(days=today.weekday())
    first = monday - timedelta(weeks=TREND_WEEKS - 1)
    active = {}
    for uid, day in FoodDiary.objects.filter(
            user_id__in=[u.pk for u in clients], date__gte=first,
            date__lte=today, calories_actual__gt=0).values_list(
            'user_id', 'date'):
        active.setdefault((day - first).days // 7, set()).add(uid)
    new = {}
    for user in clients:
        joined = timezone.localdate(user.date_joined)
        if joined >= first:
            index = (joined - first).days // 7
            new[index] = new.get(index, 0) + 1
    return [{'start': first + timedelta(weeks=i),
             'active': len(active.get(i, ())),
             'new': new.get(i, 0)} for i in range(TREND_WEEKS)]


def fox_block(since):
    from django.conf import settings
    from django.db.models import Sum

    from aicoach.coach import month_spend
    from aicoach.models import AiMessage, AiUsage

    answers = AiMessage.objects.filter(role=AiMessage.Role.COACH,
                                       created_at__gte=since)
    rated = answers.exclude(feedback__isnull=True)
    liked = rated.filter(feedback__gt=0).count()
    spent = AiUsage.objects.filter(created_at__gte=since).aggregate(
        total=Sum('cost_usd'))['total']
    return {
        'answers': answers.count(),
        'liked_percent': share(liked, rated.count()),
        'spent_usd': round(float(spent or 0), 2),
        'month_usd': round(month_spend(), 2),
        'budget_usd': float(getattr(settings, 'AI_MONTHLY_BUDGET_USD', 0)
                            or 0) or None,
    }


def channels_block(clients):
    from tgbot.models import NotificationSettings, TelegramAccount

    ids = [u.pk for u in clients]
    telegram = set(TelegramAccount.objects.filter(
        user_id__in=ids, can_write=True).values_list('user_id', flat=True))
    reports = NotificationSettings.objects.filter(
        user_id__in=telegram, daily_report=True).count()
    fatsecret = sum(1 for u in clients
                    if u.fatsecret_token and u.fatsecret_secret)
    return {
        'fatsecret_percent': share(fatsecret, len(clients)),
        'telegram_percent': share(len(telegram), len(clients)),
        'reports_percent': share(reports, len(clients)),
    }


def course_block(clients, today):
    from course.models import Enrollment, Lesson, LessonRead

    total = Lesson.objects.filter(is_published=True).count()
    ids = [u.pk for u in clients]
    enrolled = list(Enrollment.objects.filter(user_id__in=ids)
                    .values_list('user_id', flat=True))
    reads = (LessonRead.objects
             .filter(user_id__in=enrolled, lesson__is_published=True)
             .values('user_id').annotate(n=Count('id')))
    read = {row['user_id']: row['n'] for row in reads}
    finished = {uid for uid in enrolled if total and read.get(uid, 0) >= total}
    by_id = {u.pk: u for u in clients}
    finished_users = [by_id[uid] for uid in finished]
    others = [u for u in clients if u.pk not in finished]
    return {
        'enrolled': len(enrolled),
        'finished': len(finished),
        'avg_read': (round(sum(read.get(uid, 0) for uid in enrolled)
                           / len(enrolled), 1) if enrolled else None),
        'total': total,
        # Does the onboarding work: kept on day 30, finished vs the rest.
        'retention_30_finished': retention(finished_users, 30, today, 365),
        'retention_30_others': retention(others, 30, today, 365),
    }


def coaches_block(today):
    from coaching.access import coached_ids
    from coaching.attention import attention_for
    from coaching.models import CoachClient, DayComment
    from training.models import Project

    rows = []
    week_ago = today - timedelta(days=6)
    for coach in User.objects.filter(role=User.Roles.COACH, is_active=True):
        ids = coached_ids(coach)
        planned = set(Project.objects.filter(user_id__in=ids)
                      .values_list('user_id', flat=True))
        waiting = CoachClient.objects.filter(
            client_id__in=ids).exclude(client_id__in=planned).count()
        by_day = dict(DayComment.objects.filter(
            coach=coach, date__gte=week_ago).values('date').annotate(
            n=Count('id')).values_list('date', 'n'))
        days = [by_day.get(week_ago + timedelta(days=i), 0)
                for i in range(7)]
        rows.append({
            'username': coach.username,
            'name': (' '.join(p for p in (coach.first_name, coach.last_name)
                              if p) or coach.username),
            'clients': len(ids),
            'waiting': waiting,
            'attention': len(attention_for(coach)),
            'comments_week': sum(days),
            'comments_days': days,
        })
    rows.sort(key=lambda r: -r['clients'])
    return rows


def applications_block(since):
    from questionnaire import flow
    from questionnaire.models import Questionnaire

    apps = list(flow.without_coach_accounts(Questionnaire.objects)
                .filter(created_at__gte=since)
                .select_related('progress', 'user__project_user'))
    stages = [flow.stage_of(q) for q in apps]
    stage = flow.Stage
    active = sum(1 for st in stages if st == stage.ACTIVE)
    # How far each got: a closed one was at least written to.
    contacted = sum(1 for st in stages if st != stage.NEW)
    assigned = sum(1 for st in stages
                   if st in (stage.ASSIGNED, stage.ACTIVE))
    hours = [(q.progress.first_response_at - q.created_at).total_seconds()
             / 3600 for q in apps
             if flow.getattr_progress(q) is not None
             and q.progress.first_response_at]
    return {
        'received': len(apps),
        'contacted': contacted,
        'assigned': assigned,
        'active': active,
        'active_percent': share(active, len(apps)),
        'median_response_hours': round(median(hours), 1) if hours else None,
    }


def analytics(period=30, now=None):
    from coaching.models import CoachClient
    from training.models import Project

    now = now or timezone.now()
    today = timezone.localdate(now)
    since = now - timedelta(days=period)
    clients = list(User.objects.filter(role=User.Roles.USER,
                                       is_active=True))
    ids = [u.pk for u in clients]
    with_plan = set(Project.objects.filter(user_id__in=ids)
                    .values_list('user_id', flat=True))
    joined = set(CoachClient.objects.filter(client_id__in=ids)
                 .values_list('client_id', flat=True))
    return {
        'period_days': period,
        'clients': clients_block(clients, with_plan, joined, since, now),
        'weeks': weeks_block(clients, today),
        'fox': fox_block(since),
        'engagement': engagement_block(clients, with_plan, today, period),
        'channels': channels_block(clients),
        'course': course_block(clients, today),
        'coaches': coaches_block(today),
        'applications': applications_block(since),
        'payments': None,  # not in the app yet
    }


class AnalyticsView(APIView):
    """GET /api/admin/analytics/?days=7|30|90 — admin only."""

    permission_classes = (IsAuthenticated, IsAdmin)

    def get(self, request):
        try:
            days = int(request.query_params.get('days', 30))
        except ValueError:
            days = 30
        return Response(analytics(min(max(days, 1), 365)))
