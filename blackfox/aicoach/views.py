"""Фокс in the app: /api/ai/…, for clients only."""

from datetime import date, timedelta

from django.db import transaction
from aicoach.facts import invalidate

from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdminOrCoach
from aicoach import assist, coach, context, programs, providers
from aicoach.models import AiMemory, AiMessage, AiPrefs
from aicoach.providers import ProviderError
from programs.admin_api import CanManageProgram

off_message = 'Фокс сейчас недоступен.'
limit_message = ('Сообщения на сегодня закончились — продолжим завтра. '
                 'План на день и подсказки работают.')
empty_message = 'Напишите сообщение.'
busy_message = 'Фокс задумался и не ответил. Попробуйте ещё раз.'
no_handoff_message = 'Это сообщение тренеру не передать.'
no_coach_message = 'У вас пока нет тренера.'
empty_program_message = 'Вставьте программу.'
long_program_message = 'Слишком длинная часть — пришлите по неделе.'
program_limit_message = ('На сегодня оформлений достаточно — продолжим '
                         'завтра.')
RECENT = 30


def unavailable():
    return Response({'detail': off_message},
                    status=status.HTTP_404_NOT_FOUND)


class BlackView(APIView):
    """GET: the conversation (Фокс writes first once a day), messages
    left today and the week's insight."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        user = request.user
        if not coach.enabled_for(user):
            return unavailable()
        try:
            if request.query_params.get('preview') != '1':
                coach.ensure_opener(user)
        except ProviderError:
            pass
        rows = list(AiMessage.objects.filter(user=user).order_by(
            '-created_at', '-id')[:RECENT])[::-1]
        tariff = coach.tariff_of(user)
        limit = coach.limits().get(tariff, coach.DAILY_LIMIT)
        return Response({
            'messages': [coach.message_data(m) for m in rows],
            'left': coach.left_today(user, limit),
            'limit': limit,
            'tariff': tariff,
            'insight': coach.insight(user),
            'has_coach': context.coach_line(user)[0] is not None,
        })


def action(request, user):
    intent = request.data.get('intent')
    if intent not in (None, 'week', 'day', 'dynamics', 'morning', 'links'):
        raise ValueError
    params = {}
    if intent in ('day', 'week'):
        start = date.fromisoformat(str(request.data.get('start')))
        scope = request.data.get('scope', 'Все')
        if (start > coach.today_of(user) or start.year < 2000
                or not isinstance(scope, str) or len(scope) > 250
                or (intent == 'week' and start.weekday())):
            raise ValueError
        params = dict(start=start, scope=scope)
    if intent == 'dynamics':
        period = request.data.get('period', 30)
        if type(period) is not int or period not in (7, 30, 90, 180):
            raise ValueError
        params = dict(period=period)
    if intent == 'links':
        params = link_params(request.data)
    return intent, params


def link_params(data):
    from aicoach.links import SPECS
    period = data.get('period')
    scope = data.get('scope')
    if (type(period) is not int or period not in (28, 90)
            or scope not in [s[0] for s in SPECS]):
        raise ValueError
    return dict(period=period, scope=scope)


class LinksView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        from aicoach.links import report
        user = request.user
        if not coach.enabled_for(user):
            return unavailable()
        period = request.query_params.get('period', '28')
        if period not in ('28', '90'):
            return Response(status=400)
        return Response(report(user, coach.today_of(user), int(period))[0])


class MessagesView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        user = request.user
        if not coach.enabled_for(user):
            return unavailable()
        text = str(request.data.get('text') or '').strip()
        if not text:
            return Response({'detail': empty_message},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            intent, params = action(request, user)
        except ValueError:
            return Response(status=400)
        try:
            message = coach.reply(user, text, intent=intent, **params)
        except coach.LimitError:
            return Response({'detail': limit_message, 'left': 0},
                            status=status.HTTP_429_TOO_MANY_REQUESTS)
        except ProviderError:
            return Response({'detail': busy_message},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({'message': coach.message_data(message),
                         'left': coach.left_today(user)},
                        status=status.HTTP_201_CREATED)


class FeedbackView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        message = get_object_or_404(AiMessage, pk=pk, user=request.user,
                                    role=AiMessage.Role.COACH)
        value = request.data.get('value')
        message.feedback = value if value in (1, -1) else None
        message.save(update_fields=['feedback'])
        return Response({'feedback': message.feedback})


class HandoffView(APIView):
    """The client sends Фокс's suggested text (maybe edited) to the coach."""

    permission_classes = (IsAuthenticated,)

    def post(self, request, pk):
        message = get_object_or_404(AiMessage, pk=pk, user=request.user,
                                    role=AiMessage.Role.COACH)
        if not message.handoff or message.handoffs.exists():
            return Response({'detail': no_handoff_message},
                            status=status.HTTP_400_BAD_REQUEST)
        text = str(request.data.get('text') or message.handoff).strip()
        if coach.send_to_coach(request.user, message, text) is None:
            return Response({'detail': no_coach_message},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(coach.message_data(message),
                        status=status.HTTP_201_CREATED)


class FoodHintView(APIView):
    """GET /api/ai/food-hint/ — «Подсказка к еде» for today, by rules
    (no AI): null until the diary has food."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        from aicoach.food_hint import hint_for

        if (request.user.role != 'user'
                or not context.prefs_of(request.user).use_diary):
            return Response(None)
        return Response(hint_for(request.user, coach.today_of(request.user)))

    def post(self, request):
        from aicoach import portions

        if not coach.enabled_for(request.user):
            return unavailable()
        if request.data == {'mode': 'protein'}:
            from aicoach import protein
            return Response(protein.review(request.user))
        data = portions.Request(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(portions.review(
            request.user, data.validated_data['options']))


class AssistView(APIView):
    """«Фокс в редакторе» of a personal program.
    GET ?day=N → the client's days before it (for the app's own checks);
    POST {"day", "title", "text", "kind": "day"|"week"} → Фокс's word on
    the day ({"points"}) or a draft of the next week ({"why", "text"})."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def program(self, slug):
        from programs.models import TrainingProgram

        program = get_object_or_404(TrainingProgram, slug=slug)
        if getattr(program, 'personal', None) is None:
            return None
        return program

    def day_of(self, raw):
        try:
            return max(int(raw), 1)
        except (TypeError, ValueError):
            return None

    def get(self, request, slug):
        program, day = self.program(slug), self.day_of(
            request.query_params.get('day'))
        if program is None or day is None:
            return Response({'detail': 'Только для персональной программы.'},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(assist.history(program, day, request.user))

    def post(self, request, slug):
        program, day = self.program(slug), self.day_of(request.data.get('day'))
        if program is None or day is None:
            return Response({'detail': 'Только для персональной программы.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if not providers.name():
            return unavailable()
        from coaching.access import can_view
        client = program.personal.client
        if (not can_view(request.user, client)
                or not context.prefs_of(client).use_programs):
            return Response(status=403)
        kind = 'week' if request.data.get('kind') == 'week' else 'day'
        text = str(request.data.get('text') or '').strip()
        if request.data.get('kind') == 'load':
            kind = 'load'
            try:
                text = assist.review_input(
                    program, day, request.data.get('days'), request.user
                )
            except ValueError:
                return Response(
                    {
                        'detail': (
                            'Проверьте даты и объём программы. Для анализа '
                            'выберите до 28 дней и 20 000 символов.'
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        if kind == 'day' and len(text) > 20000:
            return Response(
                {'detail': 'До 20 000 символов за раз.'}, status=400
            )
        if kind == 'day' and not text:
            return Response(
                {'detail': empty_program_message},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return self._answer(request, program, day, text, kind)

    def _answer(self, request, program, day, text, kind):
        try:
            found = assist.ask(request.user, program, day,
                               str(request.data.get('title') or ''), text,
                               kind)
        except programs.LimitError:
            return Response({'detail': program_limit_message},
                            status=status.HTTP_429_TOO_MANY_REQUESTS)
        except ProviderError:
            found = None
        if found is None:
            return Response({'detail': busy_message},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(found)


class PlanView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if not coach.enabled_for(request.user):
            return unavailable()
        try:
            if request.query_params.get('morning') == '1':
                from aicoach.morning import local_now
                now = local_now(request.user)
                if not 5 <= now.hour < 12:
                    return Response({})
                return Response(coach.plan(request.user).get('morning') or {})
            return Response(coach.plan(request.user))
        except ProviderError:
            return Response({'detail': busy_message},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)


def memory_data(user):
    prefs = context.prefs_of(user)
    today = coach.today_of(user)
    summary = coach.summary_of(user)
    facts = user.ai_memory.exclude(kind=AiMemory.Kind.AGREEMENT)
    agreements = user.ai_memory.filter(
        kind=AiMemory.Kind.AGREEMENT,
        until__gte=today - timedelta(days=coach.AGREEMENT_KEEP)
    ).select_related('progress').order_by(
        '-until', '-created_at')
    return {
        'facts': [{'id': f.id, 'text': f.text, 'source': f.source,
                   'kind': f.kind, 'created_at': f.created_at,
                   'until': f.until,
                   'expired': bool(f.until and f.until < today)}
                  for f in facts],
        'agreements': [{'id': a.id, 'text': a.text,
                        'created_at': a.created_at, 'until': a.until,
                        'running': a.until >= today and not getattr(
                            getattr(a, 'progress', None), 'closed', False)}
                       for a in agreements],
        'summary': summary.text or None,
        'prefs': {'suggest_memory': prefs.suggest_memory,
                  'use_devices': prefs.use_devices,
                  'use_diary': prefs.use_diary,
                  'use_programs': prefs.use_programs,
                  'use_questionnaire': prefs.use_questionnaire},
    }


class FactInput(serializers.Serializer):
    text = serializers.CharField(max_length=200)
    kind = serializers.ChoiceField(choices=coach.MEMORY_KINDS)
    until = serializers.DateField(required=False, allow_null=True)
    previous = serializers.CharField(required=False, max_length=200)
    from_chat = serializers.BooleanField(default=False)


def lock_prefs(user):
    context.prefs_of(user)
    return AiPrefs.objects.select_for_update().get(user=user)


@transaction.atomic
def write_fact(request, pk=None):
    user = request.user
    prefs = lock_prefs(user)
    form = FactInput(data=request.data)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    rows = user.ai_memory.exclude(kind='agreement')
    today = coach.today_of(user)
    if data.get('until') and data['until'] < today:
        return Response({'detail': 'Срок уже истёк.'}, status=400)
    row = get_object_or_404(rows, pk=pk) if pk else AiMemory(user=user)
    if data.get('previous', row.text) != row.text:
        return Response({'detail': 'Запись изменилась. Обновите память.'},
                        status=409)
    if data['from_chat'] and not prefs.suggest_memory:
        return Response({'detail': 'Предложения отключены.'}, status=409)
    active = rows.filter(until__isnull=True) | rows.filter(until__gte=today)
    others = active.exclude(pk=pk)
    if others.count() >= coach.MEMORY_LIMIT:
        return Response({'detail': 'Лимит — 30 записей.'}, status=409)
    text = coach.clean_fact(data['text'])
    key = coach.identity(text)
    if not key or any(coach.identity(f.text) == key for f in others):
        return Response({'detail': 'Проверьте текст. Есть повтор.'},
                        status=400)
    reset = bool(pk and row.source != 'manual')
    row.text = text
    row.source = 'chat' if data['from_chat'] else 'manual'
    row.kind = data['kind']
    row.until = data.get('until')
    row.save()
    invalidate(user, reset_chat=reset)
    return Response(memory_data(user), status=200 if pk else 201)


class MemoryView(APIView):
    """GET: the facts and what Фокс may look at; PATCH: the switches."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        return Response(memory_data(request.user))

    def post(self, request):
        return write_fact(request)

    @transaction.atomic
    def patch(self, request):
        prefs = lock_prefs(request.user)
        fields = [f for f in ('suggest_memory', 'use_diary', 'use_programs',
                              'use_questionnaire', 'use_devices')
                  if isinstance(request.data.get(f), bool)
                  and getattr(prefs, f) != request.data[f]]
        for field in fields:
            setattr(prefs, field, request.data[field])
        if fields:
            prefs.save(update_fields=fields)
            if set(fields) - {'suggest_memory'}:
                invalidate(request.user)
        return Response(memory_data(request.user))


class SummaryView(APIView):
    """DELETE: Фокс forgets the summary of past talks (the messages it
    came from stay folded, so it is not made again)."""

    permission_classes = (IsAuthenticated,)

    def delete(self, request):
        summary = coach.summary_of(request.user)
        summary.text = ''
        summary.save(update_fields=['text', 'updated_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)


class MemoryFactView(APIView):
    permission_classes = (IsAuthenticated,)

    def patch(self, request, pk):
        return write_fact(request, pk)

    def delete(self, request, pk):
        with transaction.atomic():
            lock_prefs(request.user)
            row = get_object_or_404(AiMemory, pk=pk, user=request.user)
            row.delete()
            invalidate(request.user, reset_chat=row.source != 'manual')
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProgramFormatView(APIView):
    """POST /api/admin/programs/<slug>/import/format/ {"text"} → {"text"}:
    one part of a coach's program in the import template («Оформить с
    Фоксом»). Nothing is saved; the app shows the preview."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def post(self, request, slug):
        from programs.models import TrainingProgram

        if not providers.name():
            return unavailable()
        program = get_object_or_404(TrainingProgram, slug=slug)
        text = str(request.data.get('text') or '').strip()
        if not text:
            return Response({'detail': empty_program_message},
                            status=status.HTTP_400_BAD_REQUEST)
        if len(text) > programs.LIMIT:
            return Response({'detail': long_program_message},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            formatted, tips = programs.format_part(request.user, program, text)
        except programs.LimitError:
            return Response({'detail': program_limit_message},
                            status=status.HTTP_429_TOO_MANY_REQUESTS)
        except ProviderError:
            return Response({'detail': busy_message},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({'text': formatted, 'suggestions': tips})


class FirstWeekLoadView(APIView):
    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def post(self, request):
        from datetime import date
        from coaching.access import can_view
        from django.contrib.auth import get_user_model

        try:
            start = date.fromisoformat(str(request.data.get('start')))
            client_id = int(request.data.get('client_id'))
            if not 1900 <= start.year <= 9900:
                raise ValueError
        except (TypeError, ValueError):
            return Response(
                {'detail': 'Проверьте дату и клиента.'}, status=400
            )
        client = get_object_or_404(get_user_model(), pk=client_id)
        if (not can_view(request.user, client)
                or not context.prefs_of(client).use_programs):
            return Response(
                {'detail': 'Недоступна история клиента.'}, status=403
            )
        first = request.data.get('day', 1)
        if type(first) is not int or not 1 <= first <= 7:
            return Response({'detail': 'Проверьте день старта.'}, status=400)
        start += timedelta(days=first - 1)
        if 'days' not in request.data:
            return Response(
                assist.timeline(
                    None, first, request.user, client=client, anchor=start
                )
            )
        if not providers.name():
            return unavailable()
        return self._review(request, first, client, start)

    def _review(self, request, first, client, start):
        try:
            content = assist.review_input(
                None,
                first,
                request.data['days'],
                request.user,
                client=client,
                anchor=start,
            )
            result = assist.ask(
                request.user, None, first, '', content, 'load'
            )
        except ValueError:
            return Response(
                {'detail': 'Проверьте даты и объём недели.'}, status=400
            )
        except programs.LimitError:
            return Response({'detail': program_limit_message}, status=429)
        except ProviderError:
            result = None
        return (
            Response(result)
            if result
            else Response({'detail': busy_message}, status=503)
        )


class FirstWeekFormatView(APIView):
    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def post(self, request):
        from datetime import date

        text = request.data.get('text')
        try:
            start = date.fromisoformat(str(request.data.get('start')))
        except ValueError:
            return Response({'detail': 'Укажите дату старта.'}, status=400)
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > programs.LIMIT
        ):
            return Response(
                {'detail': 'Нужен текст до 6000 символов.'}, status=400
            )
        if not providers.name() or request.user.role not in (
            'admin',
            'coach',
        ):
            return unavailable()
        try:
            formatted, tips = programs.format_part(
                request.user, None, text, start=start
            )
        except programs.LimitError:
            return Response({'detail': program_limit_message}, status=429)
        except ProviderError:
            return Response({'detail': busy_message}, status=503)
        return Response({'text': formatted, 'suggestions': tips})


class DayEffortView(APIView):
    """POST /api/admin/programs/<slug>/estimate/ {"title", "text"} →
    {"effort", "minutes", "why"}: Фокс's guess at a day's heaviness and
    length. Nothing is saved; the coach sees it and can change it."""

    permission_classes = (IsAuthenticated, CanManageProgram)

    def post(self, request, slug):
        if not providers.name():
            return unavailable()
        text = str(request.data.get('text') or '').strip()
        if not text:
            return Response({'detail': empty_program_message},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            found = programs.estimate_day(
                request.user, str(request.data.get('title') or ''), text)
        except programs.LimitError:
            return Response({'detail': program_limit_message},
                            status=status.HTTP_429_TOO_MANY_REQUESTS)
        except ProviderError:
            return Response({'detail': busy_message},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        if found is None:
            return Response({'detail': busy_message},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(found)
