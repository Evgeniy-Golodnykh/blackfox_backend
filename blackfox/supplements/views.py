import datetime as dt
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import IsAdminOrCoach
from coaching.access import can_view
from course.progress import local_today
from supplements.models import (
    Slot, SupplementItem, SupplementLog, SupplementSettings,
)
from supplements.services import (
    BACK_DAYS, active, day_plan, history, item_data, mark, offers,
    settings_of, stats,
)

User = get_user_model()
State = SupplementItem.State

taken_slot_message = 'Эта добавка уже стоит на это время.'
bad_date_message = f'Отметить можно сегодня и за {BACK_DAYS} дней назад.'
not_client_message = 'Рекомендовать можно только клиенту.'


class ItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplementItem
        fields = ('id', 'code', 'name', 'dose', 'slot', 'note', 'comment')
        read_only_fields = ('id',)


class SettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplementSettings
        fields = ('morning', 'day', 'pre', 'evening', 'reminders', 'hidden')


def overview(user, today):
    """Everything the app shows: the schedule, today's plan with ticks,
    the coach's recommendations, the week's stats and the 30-day history."""

    items = SupplementItem.objects.filter(user=user).exclude(
        state=State.DECLINED).select_related('recommended_by')
    return {
        'today': today,
        'settings': SettingsSerializer(settings_of(user)).data,
        'items': [item_data(i) for i in items if i.state == State.ACTIVE],
        'offers': offers(user),
        'plan': day_plan(user, today),
        'stats': stats(user, today),
        'history': history(user, today),
    }


def saved(serializer, **extra):
    """Save, or the «already at this time» error as a Response."""

    try:
        with transaction.atomic():
            if (extra.get('state') == State.ACTIVE
                    and serializer.instance is None):
                # A declined offer must not reserve a slot.
                SupplementItem.objects.filter(
                    user=extra['user'], state=State.DECLINED,
                    code=serializer.validated_data['code'],
                    slot=serializer.validated_data['slot']).delete()
            serializer.save(**extra)
    except IntegrityError:
        return Response({'slot': [taken_slot_message]},
                        status=status.HTTP_400_BAD_REQUEST)
    return None


class SupplementsView(APIView):
    """GET /api/supplements/ — the client's own overview."""

    permission_classes = (IsAuthenticated,)

    def get(self, request):
        return Response(overview(request.user, local_today(request.user)))


class ItemsView(APIView):
    """POST /api/supplements/items/ {code, name, dose, slot, note}."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        serializer = ItemSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        error = saved(serializer, user=request.user, state=State.ACTIVE,
                      comment='')
        if error:
            return error
        settings_of(request.user)  # a row to keep «hidden» in
        SupplementSettings.objects.filter(user=request.user).update(
            hidden=False)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ItemView(APIView):
    """PATCH / DELETE /api/supplements/items/<id>/ — the client's own."""

    permission_classes = (IsAuthenticated,)

    def item(self, request, pk):
        return get_object_or_404(SupplementItem, user=request.user, pk=pk)

    def patch(self, request, pk):
        serializer = ItemSerializer(self.item(request, pk), data=request.data,
                                    partial=True)
        serializer.is_valid(raise_exception=True)
        return saved(serializer) or Response(serializer.data)

    def delete(self, request, pk):
        self.item(request, pk).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AnswerView(APIView):
    """POST /api/supplements/items/<id>/accept/ or …/decline/ — the client
    answers a coach's recommendation."""

    permission_classes = (IsAuthenticated,)

    def post(self, request, pk, answer):
        if answer not in ('accept', 'decline'):
            return Response(status=status.HTTP_404_NOT_FOUND)
        item = get_object_or_404(SupplementItem, user=request.user, pk=pk,
                                 state=State.OFFERED)
        item.state = State.ACTIVE if answer == 'accept' else State.DECLINED
        item.save(update_fields=['state'])
        return Response(overview(request.user, local_today(request.user)))


class SettingsView(APIView):
    """PATCH /api/supplements/settings/ {morning, day, pre, evening,
    reminders, hidden}."""

    permission_classes = (IsAuthenticated,)

    def patch(self, request):
        serializer = SettingsSerializer(settings_of(request.user),
                                        data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


def chosen_date(request):
    today = local_today(request.user)
    raw = request.data.get('date')
    if not raw:
        return today
    try:
        value = dt.date.fromisoformat(str(raw))
    except ValueError:
        return None
    if today - timedelta(days=BACK_DAYS) <= value <= today:
        return value
    return None


class LogView(APIView):
    """POST /api/supplements/log/ — tick: {"item": id} or {"slot": …}
    (everything of that part of the day), "status": taken | skipped | null
    (untick), "date" (today if not given). Answers with the overview."""

    permission_classes = (IsAuthenticated,)

    def post(self, request):
        day = chosen_date(request)
        if day is None:
            return Response({'date': [bad_date_message]},
                            status=status.HTTP_400_BAD_REQUEST)
        value = request.data.get('status')
        if value is not None and value not in SupplementLog.Status.values:
            return Response({'status': ['taken, skipped или null.']},
                            status=status.HTTP_400_BAD_REQUEST)
        items = active(request.user)
        if request.data.get('item') is not None:
            items = items.filter(pk=request.data.get('item'))
        elif request.data.get('slot') in Slot.values:
            items = items.filter(slot=request.data['slot'])
        else:
            return Response({'item': ['Укажите добавку или время дня.']},
                            status=status.HTTP_400_BAD_REQUEST)
        mark(items, day, value)
        return Response(overview(request.user, local_today(request.user)))


def client_of(request, username):
    client = get_object_or_404(User, username=username)
    if not can_view(request.user, client) or client.pk == request.user.pk:
        return None
    return client


def coach_overview(client):
    data = overview(client, local_today(client))
    data['declined'] = [item_data(i) for i in SupplementItem.objects.filter(
        user=client, state=State.DECLINED).select_related('recommended_by')]
    return data


class ClientSupplementsView(APIView):
    """GET /api/coach/clients/<username>/supplements/ — the client's intake
    for their coach (and admins), read only.
    POST {code, name, dose, slot, comment} — recommend a supplement: the
    client sees it in the app and gets a message from the bot."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def get(self, request, username):
        client = client_of(request, username)
        if client is None:
            return Response(status=status.HTTP_403_FORBIDDEN)
        return Response(coach_overview(client))

    def post(self, request, username):
        client = client_of(request, username)
        if client is None:
            return Response(status=status.HTTP_403_FORBIDDEN)
        if client.role != User.Roles.USER:
            return Response({'detail': not_client_message},
                            status=status.HTTP_400_BAD_REQUEST)
        serializer = ItemSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # A recommendation the client declined before can be made again.
        SupplementItem.objects.filter(
            user=client, code=serializer.validated_data['code'],
            slot=serializer.validated_data['slot'],
            state=State.DECLINED).delete()
        error = saved(serializer, user=client, state=State.OFFERED,
                      recommended_by=request.user)
        if error:
            return error
        SupplementSettings.objects.get_or_create(user=client)
        SupplementSettings.objects.filter(user=client).update(hidden=False)
        from supplements.bot import tell_client

        transaction.on_commit(lambda: tell_client(serializer.instance))
        return Response(coach_overview(client),
                        status=status.HTTP_201_CREATED)


class ClientRecommendationView(APIView):
    """DELETE /api/coach/clients/<username>/supplements/<id>/ — withdraw a
    recommendation the client hasn't added (or declined)."""

    permission_classes = (IsAuthenticated, IsAdminOrCoach)

    def delete(self, request, username, pk):
        client = client_of(request, username)
        if client is None:
            return Response(status=status.HTTP_403_FORBIDDEN)
        item = get_object_or_404(
            SupplementItem, user=client, pk=pk,
            state__in=[State.OFFERED, State.DECLINED])
        item.delete()
        return Response(coach_overview(client))
