"""The admin writes the programs in the app: their days (topic and the
easy / base / hard versions) and whether the program is open; creates
one-off programs (a fixed length, bought once) and opens access for the
clients who paid (there's no online payment yet)."""

from datetime import date, timedelta

from programs.drafts import publishes_draft
from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView


from api.permissions import IsAdmin, IsAdminOrCoach
from course.progress import local_today
from programs.access import (
    full_access_until, has_paid, is_free, is_once, visible_from,
)
from programs.models import (
    ProgramDay, ProgramEnrollment, ProgramInfo, ProgramPrice,
    ProgramSchedule, TrainingProgram, WorkoutLog,
)
from programs.staff import clients_of, person, program_stats

User = get_user_model()
INFO_FIELDS = ('summary', 'weeks', 'days_per_week', 'minutes')
# What a program's coach may change; the rest (the card, type, price,
# who leads it) is the admin's.
AUTHOR_FIELDS = ('is_published', 'starts_on')
admin_only_message = 'Это меняет администратор.'
no_weeks_message = 'Для разовой программы укажите, сколько недель.'


# While their own program is a draft (or returned), its coach also edits
# the card; the price they give is a proposal for the admin.
DRAFT_FIELDS = AUTHOR_FIELDS + INFO_FIELDS + ('title', 'price')
not_approved_message = ('Программу ещё не одобрил администратор — '
                        'отправьте её на проверку.')


def review_of(program):
    from programs.models import ProgramReview

    return ProgramReview.objects.filter(program=program).first()


def is_draft(program):
    from programs.models import ProgramReview

    review = review_of(program)
    return bool(review and review.status in (
        ProgramReview.Status.DRAFT, ProgramReview.Status.RETURNED))


def author_may(request, program):
    """A program's coach changes AUTHOR_FIELDS — and the card while it's
    their draft."""

    allowed = DRAFT_FIELDS if is_draft(program) else AUTHOR_FIELDS
    return request.user.is_admin or all(key in allowed
                                        for key in request.data)


def review_data(program):
    review = review_of(program)
    if review is None:
        return None
    return {
        'status': review.status,
        'comment': review.comment,
        'proposed_price': review.proposed_price,
        'new_direction': review.new_direction,
        'created_by': person(review.created_by) if review.created_by
        else None,
    }


class CanManageProgram(BasePermission):
    """The admin, or a coach the admin added to this program."""

    message = 'Эта программа ведётся не вами.'

    def has_permission(self, request, view):
        from programs.staff import can_manage

        slug = view.kwargs.get('slug')
        program = TrainingProgram.objects.filter(slug=slug).first()
        if program is None:
            return request.user.is_authenticated  # → 404 in the view
        return can_manage(request.user, program)


class DaySerializer(serializers.ModelSerializer):
    class Meta:
        model = ProgramDay
        fields = ('day', 'title', 'base', 'easy', 'hard', 'effort',
                  'minutes')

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


def program_data(program, today=None):
    from programs.access import personal_of

    schedule = schedule_for(program)
    calendar = schedule.mode == ProgramSchedule.Mode.CALENDAR
    starts = schedule.starts_on if calendar else None
    personal = personal_of(program)
    if personal is not None:
        # Day 1 is the client's start: the editor shows real dates.
        starts = ProgramEnrollment.objects.filter(
            program=program, user=personal.client).values_list(
            'started_on', flat=True).first()
    days = list(program.days.all())

    def when(day):
        return starts + timedelta(days=day - 1) if starts else None

    info = ProgramInfo.objects.filter(program=program).first()
    return {
        'slug': program.slug,
        'title': program.title,
        'is_published': program.is_published,
        'is_group': program.is_group,
        'price': price_of(program),
        # Written in the app (one-off programs): its shop card.
        'kind': info.kind if info else 'subscription',
        'label': label_of(program),
        'sport': info.sport if info else None,
        **{f: getattr(info, f) if info else None for f in INFO_FIELDS},
        'mode': schedule.mode,
        'starts_on': starts if personal else schedule.starts_on,
        # A coach's program for one client (one version a day, no shop).
        'personal': ({'client': personal.client.get_full_name()
                      or personal.client.username}
                     if personal else None),
        # Calendar: the program's day number today and the last date with
        # a workout written.
        'today_day': ((date.today() - starts).days + 1) if starts else None,
        'scheduled_until': when(days[-1].day) if days and starts else None,
        'days': [{'day': d.day, 'title': d.title, 'date': when(d.day)}
                 for d in days],
        'clients': clients_of(program).count(),
        'authors': [person(a.user) for a in program.authors.select_related(
            'user')],
        'stats': program_stats(program, today or date.today()),
        'review': review_data(program),
    }


class InfoSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProgramInfo
        fields = ('sport', 'summary', 'weeks', 'days_per_week', 'minutes')
        extra_kwargs = {'weeks': {'required': False}}


def new_slug(sport):
    n = 1
    while TrainingProgram.objects.filter(slug=f'{sport}-{n}').exists():
        n += 1
    return f'{sport}-{n}'


class AdminProgramsView(APIView):
    """GET /api/admin/programs/ — every program with its days.
    A coach — the programs they lead.
    POST {"kind", "sport", "title", "summary", "weeks", "days_per_week",
    "minutes", "price"} — admin: a new program (closed until opened)."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        from programs.staff import managed_programs

        return Response([program_data(p)
                         for p in managed_programs(request.user)])

    @publishes_draft
    def post(self, request):
        from programs.staff import duties_of

        coach = not request.user.is_admin
        if coach and not (duties_of(request.user) or {}).get('programs'):
            return Response({'detail': admin_only_message},
                            status=status.HTTP_403_FORBIDDEN)
        serializer = InfoSerializer(data=request.data)
        errors = {}
        kind = request.data.get('kind') or ProgramInfo.Kind.ONCE
        if kind not in ProgramInfo.Kind.values:
            errors['kind'] = ['subscription или once.']
        if kind == ProgramInfo.Kind.ONCE and not request.data.get('weeks'):
            errors['weeks'] = [no_weeks_message]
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
            once = kind == ProgramInfo.Kind.ONCE
            ProgramSchedule.objects.create(
                program=program, mode=ProgramSchedule.Mode.PERSONAL if once
                else ProgramSchedule.Mode.CALENDAR)
            serializer.save(program=program, kind=kind,
                            weeks=serializer.validated_data.get('weeks')
                            if once else None)
            if coach:
                # The coach's own: a draft they lead, the price a proposal.
                from programs.models import ProgramAuthor, ProgramReview

                ProgramAuthor.objects.create(program=program,
                                             user=request.user)
                ProgramReview.objects.create(
                    program=program, created_by=request.user,
                    proposed_price=price,
                    new_direction=str(request.data.get('new_direction')
                                      or '').strip()[:120])
            elif price is not None:
                ProgramPrice.objects.create(program=program, rubles=price)
            if 'initial_days' in request.data:
                from programs.groups import fill_catalog

                fill_catalog(program, request.data, coach)
        return Response(program_data(program),
                        status=status.HTTP_201_CREATED)


class AdminProgramView(APIView):
    """GET / PATCH {"is_published", "title"} /api/admin/programs/<slug>/."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def get(self, request, slug):
        return Response(program_data(
            get_object_or_404(TrainingProgram, slug=slug)))

    def patch(self, request, slug):
        program = get_object_or_404(TrainingProgram, slug=slug)
        if not author_may(request, program):
            return Response({'detail': admin_only_message},
                            status=status.HTTP_403_FORBIDDEN)
        schedule = schedule_for(program)
        errors = {}
        once = is_once(program)
        if not once:  # a one-off program always runs from the client's day 1
            apply_schedule(schedule, request.data, errors)
        if program.is_group and (not schedule.starts_on
                                 or schedule.mode != 'calendar'):
            errors['starts_on'] = ['Укажите дату начала группы.']
        info_serializer = info_change(program, request.data, errors)
        apply_publish(program, request.data, errors)
        if (program.is_published
                and schedule.mode == ProgramSchedule.Mode.CALENDAR
                and not schedule.starts_on):
            errors['starts_on'] = ['Для сквозной программы нужна дата '
                                   'первого дня.']
        if str(request.data.get('title', '')).strip():
            program.title = str(request.data['title']).strip()[:120]
        price = parse_price(request.data, errors)
        label = parse_label(request, errors)
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)
        if label is not None:
            save_label(program, label)
        if 'price' in request.data:
            save_price(program, price, request.user)
        if info_serializer is not None:
            info_serializer.save()
        schedule.save()
        program.save()
        return Response(program_data(program))


def label_of(program):
    from programs.models import ProgramLabel

    row = ProgramLabel.objects.filter(program=program).first()
    return row.text if row else ''


def parse_label(request, errors):
    """The card's mark from request.data['label'] («» — none), or None
    when not given. The admin's only."""

    if 'label' not in request.data:
        return None
    if not request.user.is_admin:
        errors['label'] = [admin_only_message]
        return None
    text = str(request.data.get('label') or '').strip().upper()
    if len(text) > 12:
        errors['label'] = ['Метка — до 12 символов.']
    return text


def save_label(program, text):
    from programs.models import ProgramLabel

    if text:
        ProgramLabel.objects.update_or_create(program=program,
                                              defaults={'text': text})
    else:
        ProgramLabel.objects.filter(program=program).delete()


def apply_publish(program, data, errors):
    """Open / close; a coach's program — only once approved."""

    if 'is_published' not in data:
        return
    if program.is_group:
        errors['is_published'] = ['Группа доступна только участникам.']
        return
    program.is_published = bool(data['is_published'])
    review = review_of(program)
    if (program.is_published and review is not None
            and review.status != review.Status.APPROVED):
        errors['is_published'] = [not_approved_message]


def save_price(program, price, user):
    """The admin sets the price; a coach (their draft) proposes one."""

    if user.is_admin:
        ProgramPrice.objects.update_or_create(program=program,
                                              defaults={'rubles': price})
        return
    review = review_of(program)
    review.proposed_price = price
    review.save(update_fields=['proposed_price'])


def info_change(program, data, errors):
    """A checked serializer for the card fields in data, or None."""

    info = ProgramInfo.objects.filter(program=program).first()
    patch = {f: data[f] for f in INFO_FIELDS if f in data}
    if info is None or not patch:
        return None
    serializer = InfoSerializer(info, data=patch, partial=True)
    if not serializer.is_valid():
        errors.update(serializer.errors)
    return serializer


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
    if not 0 <= price <= 1_000_000:
        errors['price'] = ['Цена — целое число рублей; 0 — бесплатно.']
    return price


class AdminDaysView(APIView):
    """POST /api/admin/programs/<slug>/days/ — add a day.
    DELETE — clear the program: every workout nobody has done goes; the
    ones in clients' diaries stay (their entries would go with them)."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def delete(self, request, slug):
        program = get_object_or_404(TrainingProgram, slug=slug)
        days = program.days.all()
        safe = days.filter(logs__isnull=True, comments__isnull=True)
        kept = days.count() - safe.count()
        deleted, _ = safe.delete()
        return Response({'deleted': deleted, 'kept': kept})

    @publishes_draft
    def post(self, request, slug):
        program = get_object_or_404(TrainingProgram, slug=slug)
        serializer = DaySerializer(data=request.data,
                                   context={'program': program})
        serializer.is_valid(raise_exception=True)
        serializer.save(program=program)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class AdminDeleteProgramView(APIView):
    """DELETE /api/admin/programs/<slug>/delete/ {"title"} — the admin
    deletes a program written in the app, while it has no participants;
    the title typed again guards against a slip."""

    permission_classes = (IsAuthenticated, IsAdmin)

    @transaction.atomic
    def delete(self, request, slug):
        program = get_object_or_404(
            TrainingProgram.objects.select_for_update(), slug=slug)
        if not ProgramInfo.objects.filter(program=program).exists():
            return Response({'detail': 'Эта программа встроена в приложение '
                                       '— её можно только закрыть.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if clients_of(program).exists():
            return Response({'detail': 'В программе есть участники — '
                                       'закройте её для новых клиентов.'},
                            status=status.HTTP_409_CONFLICT)
        # Authors and admins are omitted from clients_of but can log workouts.
        # Lock parents before checking history so a concurrent save cannot
        # be collected by the cascading delete.
        days = list(program.days.select_for_update().order_by('pk')
                    .values_list('pk', flat=True))
        if (
            WorkoutLog.objects.filter(day_id__in=days).exists()
            or program.days.filter(comments__isnull=False).exists()
        ):
            return Response(
                {
                    'detail': 'В программе есть результаты или сообщения. '
                    'Закройте доступ вместо удаления.'
                },
                status=status.HTTP_409_CONFLICT,
            )
        typed = str(request.data.get('title') or '').strip().lower()
        if typed != program.title.strip().lower():
            return Response({'title': ['Введите название программы.']},
                            status=status.HTTP_400_BAD_REQUEST)
        program.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminPhotoView(APIView):
    """POST (multipart «image») / DELETE /api/admin/programs/<slug>/photo/
    — the program's own photo (without one — the direction's). The admin;
    a coach — while the program is their draft, like the rest of the card."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def post(self, request, slug):
        from django.core.files.base import ContentFile

        from programs.models import ProgramPhoto
        from tgbot.feedback import to_jpeg

        program = get_object_or_404(TrainingProgram, slug=slug)
        if not (request.user.is_admin or is_draft(program)):
            return Response({'detail': admin_only_message},
                            status=status.HTTP_403_FORBIDDEN)
        upload = request.FILES.get('image')
        jpeg = to_jpeg(upload) if upload else None
        if jpeg is None:
            return Response({'image': ['Нужна фотография (JPG или PNG, '
                                       'до 10 МБ).']},
                            status=status.HTTP_400_BAD_REQUEST)
        row = ProgramPhoto.objects.filter(program=program).first()
        if row is not None:
            row.image.delete(save=False)
        else:
            row = ProgramPhoto(program=program)
        row.image.save(f'{program.slug}.jpg', ContentFile(jpeg), save=True)
        return Response({'photo': request.build_absolute_uri(row.image.url)})

    def delete(self, request, slug):
        from programs.models import ProgramPhoto

        program = get_object_or_404(TrainingProgram, slug=slug)
        if not (request.user.is_admin or is_draft(program)):
            return Response({'detail': admin_only_message},
                            status=status.HTTP_403_FORBIDDEN)
        row = ProgramPhoto.objects.filter(program=program).first()
        if row is not None:
            row.image.delete(save=False)
            row.delete()
        return Response({'photo': None})


class AdminDayView(APIView):
    """GET / PUT / DELETE /api/admin/programs/<slug>/days/<day>/."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def row(self, slug, day):
        return get_object_or_404(ProgramDay, program__slug=slug, day=day)

    def get(self, request, slug, day):
        return Response(DaySerializer(self.row(slug, day)).data)

    @transaction.atomic
    @publishes_draft
    def put(self, request, slug, day):
        row = get_object_or_404(
            ProgramDay.objects.select_for_update(),
            program__slug=slug,
            day=day,
        )
        draft = getattr(request, 'program_draft', {})
        original = draft.get('original')
        if original and original != DaySerializer(row).data:
            return Response(
                {'detail': 'День изменился. Сверьте его с черновиком.'},
                status=409,
            )
        if row.logs.exists():
            return Response(
                {'detail': 'Есть результаты. Создайте новое занятие.'},
                status=409,
            )
        serializer = DaySerializer(
            row,
            data=request.data,
            partial=True,
            context={'program': row.program},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    @transaction.atomic
    def delete(self, request, slug, day):
        row = get_object_or_404(
            ProgramDay.objects.select_for_update(),
            program__slug=slug,
            day=day,
        )
        if row.logs.exists() or row.comments.exists():
            return Response(
                {
                    'detail': (
                        'Нельзя удалить занятие с результатами или '
                        'сообщениями.'
                    )
                },
                status=409,
            )
        row.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ImportDaySerializer(DaySerializer):
    def validate_day(self, value):
        return value  # duplicates are checked across the whole upload


def check_week(program, data, days):
    if data.get('replace') or data.get('publish'):
        return 'Неделя добавляется без замены программы.'
    if not (program.is_group or program.is_published):
        return 'Программа закрыта.'
    if program.is_group:
        members = list(clients_of(program).select_for_update()
                       .values_list('pk', flat=True))
        if not members or sorted(members) != data.get('members'):
            return 'Состав группы изменился. Откройте программу заново.'
    schedule = ProgramSchedule.objects.select_for_update().get(program=program)
    start = schedule.starts_on
    if (start.isoformat() if start else None) != data.get('origin'):
        return 'Дата старта изменилась. Откройте программу заново.'
    if (max(days) - min(days) >= 7
            or program.days.filter(day__in=days).exists()):
        return 'Проверьте неделю. Даты уже заняты или выбрано более семи дней.'
    if is_once(program) and max(days) > program.info.weeks * 7:
        return 'Дни за пределами программы.'
    return None


class AdminImportView(APIView):
    """POST /api/admin/programs/<slug>/import/ {"days": [...], "replace"}
    — the whole program at once (parsed in the app, shown as a preview).
    Days that exist are rewritten, new ones added; with "replace": true
    the days not in the upload are deleted. All or nothing."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    @staticmethod
    def prepare_publication(program):
        from programs.access import personal_of

        if program.is_group:
            return None
        if personal_of(program):
            return 'Используйте календарь клиента.'
        errors = {}
        apply_publish(program, {'is_published': True}, errors)
        if errors:
            return not_approved_message
        schedule = schedule_for(program)
        if (schedule.mode == ProgramSchedule.Mode.CALENDAR
                and not schedule.starts_on):
            return 'Сначала задайте дату начала программы.'
        return None

    @publishes_draft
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
        return self.write_days(request, program, serializer, days)

    def before_write(self, program, data, days):
        if data.get('append_week') is True:
            error = check_week(program, data, days)
            if error:
                return Response({'detail': error}, status=409)
        if data.get('publish') is True:
            error = self.prepare_publication(program)
            if error:
                return Response({'detail': error}, status=400)
        return None

    def write_days(self, request, program, serializer, days):
        created = updated = 0
        with transaction.atomic():
            program = TrainingProgram.objects.select_for_update().get(
                pk=program.pk)
            error = self.before_write(program, request.data, days)
            if error:
                return error
            publish = request.data.get('publish') is True
            deleted = 0
            affected = program.days.select_for_update()
            if request.data.get('replace') is not True:
                affected = affected.filter(day__in=days)
            ids = list(affected.values_list('pk', flat=True))
            protected = ProgramDay.objects.filter(pk__in=ids)
            if (
                protected.filter(logs__isnull=False).exists()
                or protected.filter(comments__isnull=False).exists()
            ):
                return Response(
                    {
                        'detail': 'Импорт затрагивает результаты '
                        'или переписку. '
                        'Добавьте только новые дни.'
                    },
                    status=409,
                )
            if request.data.get('replace') is True:
                deleted, _ = (
                    ProgramDay.objects.filter(program=program)
                    .exclude(day__in=days)
                    .delete()
                )
            for row in serializer.validated_data:
                values = {k: row.get(k, '') for k in
                          ('title', 'base', 'easy', 'hard')}
                for k in ('effort', 'minutes'):
                    if k in row:
                        values[k] = row[k]
                _, new = ProgramDay.objects.update_or_create(
                    program=program, day=row['day'], defaults=values)
                created += new
                updated += not new
            if publish:
                program.save(update_fields=['is_published'])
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

    permission_classes = (IsAuthenticated, CanManageProgram)

    def get(self, request, slug):
        program = get_object_or_404(TrainingProgram, slug=slug)
        today = local_today(request.user)
        done = {}
        for user_id in WorkoutLog.objects.filter(
                day__program=program).values_list('user_id', flat=True):
            done[user_id] = done.get(user_id, 0) + 1
        return Response([enrollment_data(e, today, done.get(e.user_id, 0))
                         for e in clients_of(program).select_related(
                             'user', 'program', 'program__info',
                             'program__schedule', 'program__price')
                         .order_by('-started_on')])

    def post(self, request, slug):
        """{"user": id} — add a client with paid access (a subscription —
        30 days, a one-off program — to its end) and tell them in the bot.
        Already in — the access opens (or runs 30 more days)."""

        program = get_object_or_404(
            TrainingProgram.objects.select_related('schedule', 'info'),
            slug=slug)
        if program.is_group:
            raise serializers.ValidationError('Используйте состав группы.')
        user = User.objects.filter(pk=request.data.get('user'),
                                   role=User.Roles.USER,
                                   is_active=True).first()
        if user is None:
            return Response({'user': ['Выберите клиента.']},
                            status=status.HTTP_400_BAD_REQUEST)
        today = local_today(request.user)
        enrollment, created = ProgramEnrollment.objects.get_or_create(
            user=user, program=program, defaults={'started_on': today})
        enrollment.paid_until = full_access_until(enrollment, today)
        enrollment.save(update_fields=['paid_until'])
        text = (f'🎉 Вам открыт доступ к программе «{program.title}». '
                'Тренировки — в приложении, каждый день новая.')
        sport = program.info.sport if hasattr(program, 'info') else slug
        path = f'/more/online-programs/{sport}/{program.slug}'
        from programs.bot import tell_client

        transaction.on_commit(lambda: tell_client(user, text, path))
        done = WorkoutLog.objects.filter(user=user,
                                         day__program=program).count()
        return Response(enrollment_data(enrollment, today, done),
                        status=status.HTTP_201_CREATED if created
                        else status.HTTP_200_OK)


class CandidatesView(APIView):
    """GET /api/admin/programs/<slug>/candidates/?q= — clients to add: by
    name, login or email (at least 2 letters), up to 10. A coach sees the
    email half-hidden."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def get(self, request, slug):
        from django.db.models import Q

        program = get_object_or_404(TrainingProgram, slug=slug)
        q = str(request.query_params.get('q') or '').strip()
        if len(q) < 2:
            return Response([])
        found = Q()
        for word in q.split()[:3]:
            found &= (Q(first_name__icontains=word)
                      | Q(last_name__icontains=word)
                      | Q(username__icontains=word)
                      | Q(email__icontains=word))
        users = (User.objects.filter(found, role=User.Roles.USER,
                                     is_active=True)
                 .order_by('first_name', 'last_name', 'username')[:10])
        inside = dict(ProgramEnrollment.objects.filter(
            program=program, user__in=users).values_list('user_id', 'pk'))
        admin = request.user.is_admin
        return Response([{
            'id': u.pk,
            'name': client_name(u),
            'email': u.email if admin else hide_email(u.email),
            'enrollment': inside.get(u.pk),
        } for u in users])


def hide_email(email):
    name, _, domain = (email or '').partition('@')
    return f'{name[:2]}***@{domain}' if domain else ''


def enrollment_data(enrollment, today, done):
    return {
        'id': enrollment.pk,
        'name': client_name(enrollment.user),
        'email': enrollment.user.email,
        'started_on': enrollment.started_on,
        'paid_until': enrollment.paid_until,
        'access_from': enrollment.access_from,
        # The earliest date the client sees.
        'visible_from': visible_from(enrollment),
        'paid': has_paid(enrollment, today),
        # Price 0 ₽: open in full, no access to give or take.
        'free': is_free(enrollment.program),
        'done': done,
    }


def parse_access_dates(data):
    """(access_from, paid_until) from {"access_from", "paid_until"} — ISO
    dates, either may be absent; raises ValidationError."""

    from datetime import date

    from rest_framework.exceptions import ValidationError

    dates = {}
    for key in ('access_from', 'paid_until'):
        value = data.get(key)
        if value in (None, ''):
            dates[key] = None
            continue
        try:
            dates[key] = date.fromisoformat(str(value))
        except ValueError:
            raise ValidationError({key: ['Дата в формате ГГГГ-ММ-ДД.']})
    if (dates['access_from'] and dates['paid_until']
            and dates['access_from'] > dates['paid_until']):
        raise ValidationError(
            {'paid_until': ['«Доступ до» не раньше, чем «доступ с».']})
    return dates['access_from'], dates['paid_until']


class AdminAccessView(APIView):
    """POST /api/admin/programs/<slug>/clients/<id>/access/ — the client
    paid: a one-off program opens to its end, a subscription runs 30 more
    days. With {"access_from", "paid_until"} — access by dates: the days
    from `access_from` (earlier ones too, those before the client joined)
    up to `paid_until` inclusive. DELETE — take the access back (only the
    free week stays)."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def row(self, slug, pk):
        return get_object_or_404(
            ProgramEnrollment.objects.select_related(
                'user', 'program', 'program__info', 'program__schedule'),
            program__slug=slug, pk=pk)

    def post(self, request, slug, pk):
        enrollment = self.row(slug, pk)
        today = local_today(request.user)
        if 'access_from' in request.data or 'paid_until' in request.data:
            access_from, paid_until = parse_access_dates(request.data)
            enrollment.access_from = access_from
            enrollment.paid_until = paid_until
        else:
            enrollment.paid_until = full_access_until(enrollment, today)
        enrollment.save(update_fields=['paid_until', 'access_from'])
        return Response(self.data(enrollment, today))

    def delete(self, request, slug, pk):
        enrollment = self.row(slug, pk)
        enrollment.paid_until = None
        enrollment.access_from = None
        enrollment.save(update_fields=['paid_until', 'access_from'])
        return Response(self.data(enrollment, local_today(request.user)))

    @staticmethod
    def data(enrollment, today):
        done = WorkoutLog.objects.filter(
            user=enrollment.user, day__program=enrollment.program).count()
        return enrollment_data(enrollment, today, done)


class AdminAuthorsView(APIView):
    """POST / DELETE /api/admin/programs/<slug>/authors/ {"user": id} —
    admin: who leads the program (coaches only)."""

    permission_classes = (IsAuthenticated, IsAdmin)

    def post(self, request, slug):
        from programs.models import ProgramAuthor

        program = get_object_or_404(TrainingProgram, slug=slug)
        coach = User.objects.filter(pk=request.data.get('user'),
                                    role=User.Roles.COACH).first()
        if coach is None:
            return Response({'user': ['Выберите тренера.']},
                            status=status.HTTP_400_BAD_REQUEST)
        _, created = ProgramAuthor.objects.get_or_create(program=program,
                                                         user=coach)
        if created:
            from programs.bot import tell_coach

            text = (f'🏋️ Вас назначили тренером программы «{program.title}». '
                    'В приложении она в разделе «Программы»: участники, '
                    'подписки и тренировки — все дни открыты, каждую '
                    'можно поправить.')
            transaction.on_commit(lambda: tell_coach(coach, text))
        return Response(program_data(program))

    def delete(self, request, slug):
        from programs.models import ProgramAuthor

        program = get_object_or_404(TrainingProgram, slug=slug)
        ProgramAuthor.objects.filter(program=program,
                                     user_id=request.data.get('user')).delete()
        return Response(program_data(program))


class AdminClientDiaryView(APIView):
    """GET /api/admin/programs/<slug>/clients/<id>/diary/ — a participant's
    workouts in this program, newest first, for the admin and the
    program's coaches."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def get(self, request, slug, pk):
        enrollment = get_object_or_404(
            ProgramEnrollment.objects.select_related('user'),
            program__slug=slug, pk=pk)
        logs = WorkoutLog.objects.select_related('day').filter(
            user=enrollment.user, day__program__slug=slug)
        return Response([{
            'day': log.day.day, 'title': log.day.title, 'level': log.level,
            'done_on': log.done_on, 'result': log.result, 'feel': log.feel,
            'effort': log.effort,
            'note': log.note,
        } for log in logs])


class StaffProgramsView(APIView):
    """GET /api/staff/programs/ — the programs the user leads (the admin —
    all) with their numbers and what needs attention."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        from programs.staff import managed_programs

        today = local_today(request.user)
        return Response([program_data(p, today)
                         for p in managed_programs(request.user)])


class StaffParticipantsView(APIView):
    """GET /api/staff/participants/ — everyone in those programs: status
    (trial / paid / expired / ended), done, the last workout."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request):
        from programs.staff import managed_programs, participants

        return Response(participants(managed_programs(request.user),
                                     local_today(request.user)))


class ReviewView(APIView):
    """POST /api/admin/programs/<slug>/review/ {"action": …}:
    «submit» — the coach sends their draft for review (the admin hears);
    «approve» / «return» {"comment"} — the admin's answer (the coach
    hears). Approved — the coach may open it."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def post(self, request, slug):
        from programs.bot import tell_admin, tell_authors
        from programs.models import ProgramReview

        program = get_object_or_404(TrainingProgram, slug=slug)
        review = review_of(program)
        action = request.data.get('action')
        if review is None:
            return Response({'detail': 'Эта программа не на проверке.'},
                            status=status.HTTP_400_BAD_REQUEST)
        states = ProgramReview.Status
        if action == 'submit' and review.status in (states.DRAFT,
                                                    states.RETURNED):
            if not program.days.exists():
                return Response({'detail': 'Добавьте хотя бы одну '
                                           'тренировку.'},
                                status=status.HTTP_400_BAD_REQUEST)
            review.status = states.REVIEW
            who = review.created_by
            name = person(who)['name'] if who else 'Тренер'
            text = (f'📝 {name} прислал программу «{program.title}» на '
                    'проверку.')
            if review.new_direction:
                text += (' Предлагает новое направление: '
                         f'{review.new_direction}.')
            transaction.on_commit(lambda: tell_admin(text))
        elif action in ('approve', 'return') and request.user.is_admin:
            review.status = (states.APPROVED if action == 'approve'
                             else states.RETURNED)
            review.comment = str(request.data.get('comment') or '')[:1000]
            text = (f'✅ Программа «{program.title}» одобрена — можно '
                    'открывать её клиентам.' if action == 'approve' else
                    f'↩️ Программу «{program.title}» вернули на доработку'
                    + (f': {review.comment}' if review.comment else '.'))
            transaction.on_commit(lambda: tell_authors(program, text))
        else:
            return Response({'detail': 'Так нельзя.'},
                            status=status.HTTP_400_BAD_REQUEST)
        review.save()
        return Response(program_data(program))
