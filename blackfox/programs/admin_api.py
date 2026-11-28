"""The admin writes the programs in the app: their days (topic and the
easy / base / hard versions) and whether the program is open; creates
one-off programs (a fixed length, bought once) and opens access for the
clients who paid (there's no online payment yet)."""

from datetime import date, timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdmin
from course.progress import local_today
from programs.access import full_access_until, has_paid, is_once
from programs.models import (
    ProgramDay, ProgramEnrollment, ProgramInfo, ProgramPrice,
    ProgramSchedule, TrainingProgram, WorkoutLog,
)

INFO_FIELDS = ('summary', 'weeks', 'days_per_week', 'minutes')


class DaySerializer(serializers.ModelSerializer):
    class Meta:
        model = ProgramDay
        fields = ('day', 'title', 'base', 'easy', 'hard')

    def validate_day(self, value):
        program = self.context['program']
        taken = ProgramDay.objects.filter(program=program, day=value)
        if self.instance is not None:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError(
                f'День {value} уже есть в программе.')
        return value


def price_of(program):
    row = ProgramPrice.objects.filter(program=program).first()
    return row.rubles if row else None


def schedule_for(program):
    schedule, _ = ProgramSchedule.objects.get_or_create(program=program)
    return schedule


def program_data(program):
    schedule = schedule_for(program)
    calendar = schedule.mode == ProgramSchedule.Mode.CALENDAR
    starts = schedule.starts_on if calendar else None
    days = list(program.days.all())

    def when(day):
        return starts + timedelta(days=day - 1) if starts else None

    info = ProgramInfo.objects.filter(program=program).first()
    return {
        'slug': program.slug,
        'title': program.title,
        'is_published': program.is_published,
        'price': price_of(program),
        # Written in the app (one-off programs): its shop card.
        'kind': info.kind if info else 'subscription',
        'sport': info.sport if info else None,
        **{f: getattr(info, f) if info else None for f in INFO_FIELDS},
        'mode': schedule.mode,
        'starts_on': schedule.starts_on,
        # Calendar: the program's day number today and the last date with
        # a workout written.
        'today_day': ((date.today() - starts).days + 1) if starts else None,
        'scheduled_until': when(days[-1].day) if days and starts else None,
        'days': [{'day': d.day, 'title': d.title, 'date': when(d.day)}
                 for d in days],
        'clients': program.enrollments.count(),
    }


class InfoSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProgramInfo
        fields = ('sport', 'summary', 'weeks', 'days_per_week', 'minutes')
        extra_kwargs = {'weeks': {'required': True, 'allow_null': False}}


def new_slug(sport):
    n = 1
    while TrainingProgram.objects.filter(slug=f'{sport}-{n}').exists():
        n += 1
    return f'{sport}-{n}'


class AdminProgramsView(APIView):
    """GET /api/admin/programs/ — every program with its days.
    POST {"sport", "title", "summary", "weeks", "days_per_week", "minutes",
    "price"} — a new one-off program (closed until the admin opens it)."""

    permission_classes = (IsAuthenticated, IsAdmin)

    def get(self, request):
        return Response([program_data(p) for p in TrainingProgram.objects
                         .prefetch_related('days').all()])

    def post(self, request):
        serializer = InfoSerializer(data=request.data)
        errors = {}
        title = str(request.data.get('title') or '').strip()[:120]
        if not title:
            errors['title'] = ['Напишите название программы.']
        price = parse_price(request.data, errors)
        if not serializer.is_valid():
            errors.update(serializer.errors)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        sport = serializer.validated_data['sport']
        with transaction.atomic():
            program = TrainingProgram.objects.create(
                slug=new_slug(sport), title=title, is_published=False)
            ProgramSchedule.objects.create(
                program=program, mode=ProgramSchedule.Mode.PERSONAL)
            serializer.save(program=program, kind=ProgramInfo.Kind.ONCE)
            if price is not None:
                ProgramPrice.objects.create(program=program, rubles=price)
        return Response(program_data(program),
                        status=status.HTTP_201_CREATED)


class AdminProgramView(APIView):
    """GET / PATCH {"is_published", "title"} /api/admin/programs/<slug>/."""

    permission_classes = (IsAuthenticated, IsAdmin)

    def get(self, request, slug):
        return Response(program_data(
            get_object_or_404(TrainingProgram, slug=slug)))

    def patch(self, request, slug):
        program = get_object_or_404(TrainingProgram, slug=slug)
        schedule = schedule_for(program)
        errors = {}
        once = is_once(program)
        if not once:  # a one-off program always runs from the client's day 1
            apply_schedule(schedule, request.data, errors)
        info = ProgramInfo.objects.filter(program=program).first()
        info_patch = {f: request.data[f] for f in INFO_FIELDS
                      if f in request.data}
        info_serializer = None
        if info is not None and info_patch:
            info_serializer = InfoSerializer(info, data=info_patch,
                                             partial=True)
            if not info_serializer.is_valid():
                errors.update(info_serializer.errors)
        if 'is_published' in request.data:
            program.is_published = bool(request.data['is_published'])
        if (program.is_published
                and schedule.mode == ProgramSchedule.Mode.CALENDAR
                and not schedule.starts_on):
            errors['starts_on'] = ['Для сквозной программы нужна дата '
                                   'первого дня.']
        if str(request.data.get('title', '')).strip():
            program.title = str(request.data['title']).strip()[:120]
        price = parse_price(request.data, errors)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        if 'price' in request.data:
            ProgramPrice.objects.update_or_create(
                program=program, defaults={'rubles': price})
        if info_serializer is not None:
            info_serializer.save()
        schedule.save()
        program.save()
        return Response(program_data(program))


def apply_schedule(schedule, data, errors):
    if data.get('mode') in ProgramSchedule.Mode.values:
        schedule.mode = data['mode']
    if 'starts_on' in data:
        raw = data['starts_on']
        try:
            schedule.starts_on = date.fromisoformat(raw) if raw else None
        except (TypeError, ValueError):
            errors['starts_on'] = ['Дата в формате ГГГГ-ММ-ДД.']


def parse_price(data, errors):
    """Rubles from data['price'] (None — not set), or an error."""

    price = data.get('price')
    if price in (None, ''):
        return None
    try:
        price = int(price)
    except (TypeError, ValueError):
        price = -1
    if not 0 < price <= 1_000_000:
        errors['price'] = ['Цена — целое число рублей от 1.']
    return price


class AdminDaysView(APIView):
    """POST /api/admin/programs/<slug>/days/ — add a day."""

    permission_classes = (IsAuthenticated, IsAdmin)

    def post(self, request, slug):
        program = get_object_or_404(TrainingProgram, slug=slug)
        serializer = DaySerializer(data=request.data,
                                   context={'program': program})
        serializer.is_valid(raise_exception=True)
        serializer.save(program=program)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class AdminDayView(APIView):
    """GET / PUT / DELETE /api/admin/programs/<slug>/days/<day>/."""

    permission_classes = (IsAuthenticated, IsAdmin)

    def row(self, slug, day):
        return get_object_or_404(ProgramDay, program__slug=slug, day=day)

    def get(self, request, slug, day):
        return Response(DaySerializer(self.row(slug, day)).data)

    def put(self, request, slug, day):
        row = self.row(slug, day)
        serializer = DaySerializer(row, data=request.data, partial=True,
                                   context={'program': row.program})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, slug, day):
        self.row(slug, day).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ImportDaySerializer(DaySerializer):
    def validate_day(self, value):
        return value  # duplicates are checked across the whole upload


class AdminImportView(APIView):
    """POST /api/admin/programs/<slug>/import/ {"days": [...], "replace"}
    — the whole program at once (parsed in the app, shown as a preview).
    Days that exist are rewritten, new ones added; with "replace": true
    the days not in the upload are deleted. All or nothing."""

    permission_classes = (IsAuthenticated, IsAdmin)

    def post(self, request, slug):
        program = get_object_or_404(TrainingProgram, slug=slug)
        rows = request.data.get('days')
        if not isinstance(rows, list) or not rows:
            return Response({'days': ['Нет ни одного дня.']},
                            status=status.HTTP_400_BAD_REQUEST)
        serializer = ImportDaySerializer(data=rows, many=True,
                                         context={'program': program})
        serializer.is_valid(raise_exception=True)
        days = [row['day'] for row in serializer.validated_data]
        repeated = sorted({d for d in days if days.count(d) > 1})
        if repeated:
            listed = ', '.join(map(str, repeated))
            return Response({'days': [f'Повторяются дни: {listed}.']},
                            status=status.HTTP_400_BAD_REQUEST)
        created = updated = 0
        with transaction.atomic():
            deleted = 0
            if request.data.get('replace') is True:
                deleted, _ = (ProgramDay.objects.filter(program=program)
                              .exclude(day__in=days).delete())
            for row in serializer.validated_data:
                values = {k: row.get(k, '') for k in
                          ('title', 'base', 'easy', 'hard')}
                _, new = ProgramDay.objects.update_or_create(
                    program=program, day=row['day'], defaults=values)
                created += new
                updated += not new
        data = program_data(program)
        data.update({'created': created, 'updated': updated,
                     'deleted': deleted})
        return Response(data)


def client_name(user):
    full = ' '.join(p for p in (user.first_name, user.last_name) if p)
    return full or user.username


class AdminClientsView(APIView):
    """GET /api/admin/programs/<slug>/clients/ — who started the program,
    since when, how much is done and whether access is paid."""

    permission_classes = (IsAuthenticated, IsAdmin)

    def get(self, request, slug):
        program = get_object_or_404(TrainingProgram, slug=slug)
        today = local_today(request.user)
        done = {}
        for user_id in WorkoutLog.objects.filter(
                day__program=program).values_list('user_id', flat=True):
            done[user_id] = done.get(user_id, 0) + 1
        return Response([enrollment_data(e, today, done.get(e.user_id, 0))
                         for e in program.enrollments.select_related(
                             'user', 'program', 'program__info',
                             'program__schedule').order_by('-started_on')])


def enrollment_data(enrollment, today, done):
    return {
        'id': enrollment.pk,
        'name': client_name(enrollment.user),
        'email': enrollment.user.email,
        'started_on': enrollment.started_on,
        'paid_until': enrollment.paid_until,
        'paid': has_paid(enrollment, today),
        'done': done,
    }


class AdminAccessView(APIView):
    """POST /api/admin/programs/<slug>/clients/<id>/access/ — the client
    paid: a one-off program opens to its end, a subscription runs 30 more
    days. DELETE — take the paid access back (only the free week stays)."""

    permission_classes = (IsAuthenticated, IsAdmin)

    def row(self, slug, pk):
        return get_object_or_404(
            ProgramEnrollment.objects.select_related(
                'user', 'program', 'program__info', 'program__schedule'),
            program__slug=slug, pk=pk)

    def post(self, request, slug, pk):
        enrollment = self.row(slug, pk)
        today = local_today(request.user)
        enrollment.paid_until = full_access_until(enrollment, today)
        enrollment.save(update_fields=['paid_until'])
        return Response(self.data(enrollment, today))

    def delete(self, request, slug, pk):
        enrollment = self.row(slug, pk)
        enrollment.paid_until = None
        enrollment.save(update_fields=['paid_until'])
        return Response(self.data(enrollment, local_today(request.user)))

    @staticmethod
    def data(enrollment, today):
        done = WorkoutLog.objects.filter(
            user=enrollment.user, day__program=enrollment.program).count()
        return enrollment_data(enrollment, today, done)
