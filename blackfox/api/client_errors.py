"""POST /api/client-errors/ — a crash in someone's app, reported by the app
itself (it can't be seen on the server otherwise): forwarded to the admins'
Telegram by api.alerts. Anyone may report (a crash can happen before
login); a short throttle and length limits keep it from being a spam
channel."""

from rest_framework import exceptions, serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from api.alerts import alert, who

# Browser noise and lost connections — not a bug of ours.
IGNORED = (
    'ResizeObserver loop',
    'Script error.',
    'Failed to fetch',
    'Load failed',
    'NetworkError',
    'Network request failed',
)


class ClientErrorSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=500)
    stack = serializers.CharField(max_length=4000, required=False,
                                  allow_blank=True)
    path = serializers.CharField(max_length=300, required=False,
                                 allow_blank=True)
    trail = serializers.ListField(
        child=serializers.CharField(max_length=300), max_length=5,
        required=False)
    action = serializers.CharField(max_length=80, required=False,
                                   allow_blank=True)
    platform = serializers.CharField(max_length=40, required=False,
                                     allow_blank=True)
    kind = serializers.CharField(max_length=40, required=False,
                                 allow_blank=True)


def top_of(stack):
    """The first stack line that points somewhere: what to group by."""

    for line in (stack or '').splitlines()[1:]:
        line = line.strip()
        if line:
            return line[:200]
    return ''


def text_of(data, user):
    lines = ['📱 Ошибка в приложении', data['message']]
    if data.get('path'):
        lines.append(f'Страница: {data["path"]}')
    if data.get('action'):
        lines.append(f'Нажали: «{data["action"]}»')
    if data.get('trail'):
        lines.append('До этого: ' + ' → '.join(data['trail']))
    lines.append(f'Пользователь: {who(user)}')
    if data.get('platform'):
        lines.append(f'Где: {data["platform"]}')
    top = top_of(data.get('stack'))
    if top:
        lines.append(top)
    return '\n'.join(lines)


class OptionalJWT(JWTAuthentication):
    """Who reported, if the token still works; an expired one must not turn
    the report into a 401."""

    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except exceptions.AuthenticationFailed:
            return None


class ClientErrorView(APIView):
    authentication_classes = (OptionalJWT,)
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = 'client_errors'

    def post(self, request):
        serializer = ClientErrorSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if not any(noise in data['message'] for noise in IGNORED):
            key = f'app|{data["message"][:120]}|{top_of(data.get("stack"))}'
            # Group repeated reports per account to keep other clients visible.
            alert(f'{key}|{request.user.pk}', text_of(data, request.user))
        return Response(status=status.HTTP_204_NO_CONTENT)
