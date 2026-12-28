"""Client-owned commitments. Only explicit confirmation starts a calendar."""
from datetime import timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from aicoach import coach, context
from aicoach.models import AgreementProgress
from course.progress import zone_of

LABELS = {'weight': 'Записать вес', 'protein': 'Набрать белок по плану',
          'workout': 'Выполнить тренировку', 'steps': 'Пройти 10 000 шагов',
          'sleep': 'Спать не менее 7 часов'}
VOTES = {'closed': 'завершено досрочно',
         'repeat': 'подходит', 'easier': 'хочу проще',
         'stop': 'не подходит'}
LIMIT = 3


def offer(data):
    if not isinstance(data, dict):
        return None
    text = coach.clean_fact(data.get('text'))
    if not coach.identity(text):
        return None
    metric = data.get('metric')
    if metric not in tuple(LABELS) or text != LABELS[metric]:
        metric = 'manual'
    days = data.get('days')
    return dict(text=text, metric=metric,
                days=days if type(days) is int and 1 <= days <= 28 else 7,
                weekdays=data.get('weekdays') is True)


def rows(user):
    return user.ai_memory.filter(
        kind='agreement', until__isnull=False).select_related(
            'progress', 'coachadvice').order_by('-until', '-id')


def calendar(item, zone):
    progress = getattr(item, 'progress', None)
    if progress:
        return progress
    start = item.created_at.astimezone(zone).date()
    return AgreementProgress(agreement=item, start=min(start, item.until))


def schedule(progress, end):
    start = max(progress.start, end - timedelta(days=27))
    return [start + timedelta(days=i) for i in range((end - start).days + 1)
            if not progress.weekdays or (start.weekday() + i) % 7 < 5]


def journal(user, span, metrics):
    from tgbot.digest import weights_by_date
    from training.models import FoodDiary
    result = {}
    if 'weight' in metrics:
        result['weight'] = {d: f'{v:g} кг'.replace('.', ',') for d, v in
                            weights_by_date(user, *span).items() if v}
    if 'protein' in metrics:
        food = FoodDiary.objects.filter(
            user=user, date__range=span, protein_target__gt=0)
        result['protein'] = {
            r.date: f'{r.protein_actual:g} г' for r in food
            if (r.protein_actual or 0) >= r.protein_target}
    return result


def devices(user, span, metrics):
    from activity.cycles import sources
    from checkins.whoop_nights import night_days
    from programs.models import WhoopLink

    if not WhoopLink.objects.filter(user=user, member__isnull=False).exists():
        return {}
    result = {}
    if 'steps' in metrics:
        _, cycles = sources(user, date__range=span)
        result['steps'] = {d: f'{r.steps} шагов' for d, r in cycles.items()
                           if (r.steps or 0) >= 10000}
    if 'sleep' in metrics:
        nights = night_days(user, *span)
        result['sleep'] = {
            d: f"{r['minutes']//60} ч {r['minutes']%60} мин"
            for d, r in nights.items() if (r.get('minutes') or 0) >= 420}
    return result


def evidence(user, span, metrics):
    from programs.models import OwnWorkout, WorkoutLog
    prefs = context.prefs_of(user)
    data = journal(user, span, metrics) if prefs.use_diary else {}
    if prefs.use_devices and metrics.intersection(('steps', 'sleep')):
        data.update(devices(user, span, metrics))
    if prefs.use_programs and 'workout' in metrics:
        params = dict(user=user, done_on__range=span)
        logs = WorkoutLog.objects.filter(**params).values_list(
            'done_on', flat=True)
        own = OwnWorkout.objects.filter(done=True, **params).values_list(
            'done_on', flat=True)
        data['workout'] = dict.fromkeys(set(logs) | set(own), 'Журнал BFN')
    return data


def describe(item, progress, today, data):
    days = []
    for on in schedule(progress, item.until):
        manual = progress.marks.get(str(on))
        reading = data.get(progress.metric, {}).get(on)
        status = manual or ('done' if reading else 'empty')
        days.append(dict(date=on, status=status,
                         reading=None if manual else reading))
    return dict(id=item.pk, text=item.text, start=progress.start,
                from_coach=hasattr(item, 'coachadvice'),
                until=item.until, metric=progress.metric, days=days,
                weekdays=progress.weekdays, feedback=progress.feedback,
                running=not progress.closed and item.until >= today,
                done=sum(d['status'] == 'done' for d in days),
                skipped=sum(d['status'] == 'skip' for d in days))


def results(user, today, items):
    if not items:
        return []
    zone = zone_of(user)
    calendars = [calendar(item, zone) for item in items]
    metrics = {p.metric for p in calendars}
    start = min(p.start for p in calendars)
    data = {}
    if metrics - {'manual'}:
        data = evidence(user, (start, today), metrics)
    return [describe(item, p, today, data)
            for item, p in zip(items, calendars)]


def overview(user, today):
    return dict(today=today, items=results(user, today, list(rows(user)[:30])))


class Draft(serializers.Serializer):
    metric = serializers.ChoiceField(choices=list(LABELS) + ['manual'])
    text = serializers.CharField(max_length=200)
    days = serializers.IntegerField(min_value=1, max_value=28)
    weekdays = serializers.BooleanField(default=False)


def create(user, today, payload):
    form = Draft(data=payload)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    active = rows(user).filter(until__gte=today).exclude(progress__closed=True)
    if active.count() >= LIMIT:
        raise ValidationError('Сначала завершите одну из договорённостей.')
    text = LABELS.get(data['metric'], coach.clean_fact(data['text']))
    key = coach.identity(text)
    if not key or any(coach.identity(a.text) == key for a in active):
        raise ValidationError('Проверьте название. Такая запись уже есть.')
    end = today + timedelta(days=data['days'] - 1)
    if data['weekdays'] and not any(
            (today.weekday() + i) % 7 < 5 for i in range(data['days'])):
        raise ValidationError('В выбранном сроке нет будних дней.')
    item = user.ai_memory.create(kind='agreement', text=text, until=end)
    return AgreementProgress.objects.create(
        agreement=item, start=today, metric=data['metric'],
        weekdays=data['weekdays'])


class Mark(serializers.Serializer):
    date = serializers.DateField()
    status = serializers.ChoiceField(choices=['done', 'skip', 'empty'])


def record(progress, item, today, payload):
    form = Mark(data=payload)
    form.is_valid(raise_exception=True)
    on = form.validated_data['date']
    value = form.validated_data['status']
    if (progress.closed or on > today
            or on not in schedule(progress, item.until)):
        raise ValidationError('День недоступен для отметки.')
    if value == 'empty':
        progress.marks.pop(str(on), None)
    else:
        progress.marks[str(on)] = value
    progress.save()


def finish(user, progress, item, today, payload):
    vote = payload.get('feedback')
    if (progress.closed or vote not in tuple(VOTES)
            or (item.until >= today and vote != 'closed')):
        raise ValidationError('Проверьте итог договорённости.')
    progress.feedback = vote
    progress.closed = True
    progress.save()
    if item.until > today:
        item.until = today
        item.save(update_fields=['until'])
    if vote not in ('stop', 'closed'):
        create(user, today, payload)


class AgreementsView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        user = request.user
        return Response(overview(user, coach.today_of(user)))

    @transaction.atomic
    def post(self, request):
        from aicoach.views import lock_prefs
        user = request.user
        prefs = lock_prefs(user)
        today = coach.today_of(user)
        data = request.data
        action = data.get('action')
        if action == 'create':
            create(user, today, data)
        else:
            pk = serializers.IntegerField(min_value=1).run_validation(
                data.get('id'))
            item = get_object_or_404(rows(user), pk=pk)
            progress = calendar(item, zone_of(user))
            if action == 'mark':
                record(progress, item, today, data)
            elif action == 'finish':
                finish(user, progress, item, today, data)
            else:
                raise ValidationError('Выберите действие.')
        prefs.revision += 1
        prefs.save(update_fields=['revision'])
        return Response(overview(user, today))
