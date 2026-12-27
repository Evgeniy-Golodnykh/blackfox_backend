from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from users.models import CardLayout


CARDS = {
    'today': (
        'nutrition morning workout whoop targets energy checkin '
        'supplements cycle fats'
    ),
    'trends': (
        'whoop links weight indicators project forecast measures '
        'energy awards labs supplements'
    ),
    'training': 'calendar session week tools devices results',
}
REQUIRED = {'today': 'nutrition', 'trends': 'weight', 'training': 'session'}


class Card(serializers.Serializer):
    id = serializers.CharField(max_length=24)
    mode = serializers.ChoiceField(choices=('full', 'compact', 'hidden'))


class Layout(serializers.Serializer):
    screen = serializers.ChoiceField(choices=tuple(CARDS))
    cards = Card(many=True)

    def validate(self, attrs):
        screen, cards = attrs['screen'], attrs['cards']
        ids = [card['id'] for card in cards]
        expected = set(CARDS[screen].split())
        if screen == 'trends' and 'links' not in ids:
            expected.remove('links')
        if screen == 'today' and 'morning' not in ids:
            expected.remove('morning')
        if len(set(ids)) != len(ids) or set(ids) != expected:
            raise serializers.ValidationError('Некорректный набор карточек.')
        if any(c['id'] == REQUIRED[screen] and c['mode'] == 'hidden'
               for c in cards):
            raise serializers.ValidationError('Основной блок нельзя скрыть.')
        return attrs


class MyLayouts(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        rows = CardLayout.objects.filter(user=request.user)
        return Response(dict(rows.values_list('screen', 'cards')))

    def put(self, request):
        form = Layout(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        CardLayout.objects.update_or_create(
            user=request.user, screen=data['screen'],
            defaults={'cards': data['cards']})
        return Response(data)
