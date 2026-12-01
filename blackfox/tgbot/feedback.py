"""«Что-то не так / предложить»: a few words and maybe a screenshot,
forwarded to the owner's Telegram chat (TELEGRAM_NOTIFY_CHAT_ID)."""

import io
import logging
import threading

from django.conf import settings
from PIL import Image, UnidentifiedImageError
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from tgbot.models import TelegramAccount
from tgbot.telegram_api import send_message, send_photo

logger = logging.getLogger(__name__)

MAX_TEXT = 3000
MAX_UPLOAD = 10 * 1024 * 1024
MAX_SIDE = 1600
ROLE_NAMES = {'admin': 'админ', 'coach': 'тренер', 'user': 'клиент'}
KINDS = {'bug': 'Что-то не так', 'idea': 'Предложение'}

empty_message = 'Напишите пару слов.'
bad_image_message = 'Не получилось прочитать картинку.'
not_configured_message = 'Отправка сейчас не работает, попробуйте позже.'


def author_line(user):
    name = ' '.join(filter(None, [user.first_name, user.last_name]))
    name = name or user.username or user.email
    role = ROLE_NAMES.get(user.role, user.role)
    account = TelegramAccount.objects.filter(user=user).first()
    tg = f', @{account.username}' if account and account.username else ''
    return f'{name} ({role}, {user.email}{tg})'


def to_jpeg(upload):
    """The screenshot as a JPEG no bigger than MAX_SIDE, or None."""

    if upload.size > MAX_UPLOAD:
        return None
    try:
        image = Image.open(upload)
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        out = io.BytesIO()
        image.convert('RGB').save(out, 'JPEG', quality=85)
    except (UnidentifiedImageError, OSError, ValueError):
        return None
    return out.getvalue()


def deliver(chat, text, jpeg):
    try:
        send_message(chat, text)
        if jpeg:
            send_photo(chat, jpeg, 'Скриншот к сообщению выше')
    except Exception as err:
        logger.warning('Feedback forward failed: %s', type(err).__name__)


class FeedbackView(APIView):
    """POST /api/feedback/ (multipart): text, kind (bug|idea), screen
    (where in the app), image (optional)."""

    permission_classes = (IsAuthenticated,)
    throttle_scope = 'feedback'
    throttle_classes = (ScopedRateThrottle,)

    def post(self, request):
        text = (request.data.get('text') or '').strip()[:MAX_TEXT]
        if not text:
            return Response({'message': empty_message},
                            status=status.HTTP_400_BAD_REQUEST)
        jpeg = None
        upload = request.FILES.get('image')
        if upload:
            jpeg = to_jpeg(upload)
            if jpeg is None:
                return Response({'message': bad_image_message},
                                status=status.HTTP_400_BAD_REQUEST)
        chat = settings.TELEGRAM_NOTIFY_CHAT_ID
        if not chat or not settings.TELEGRAM_BOT_TOKEN:
            return Response({'message': not_configured_message},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        kind = KINDS.get(request.data.get('kind'), 'Сообщение')
        screen = (request.data.get('screen') or '').strip()[:100]
        lines = [f'💬 {kind} от {author_line(request.user)}']
        if screen:
            lines.append(f'Экран: {screen}')
        lines += ['', text]
        threading.Thread(target=deliver, args=(chat, '\n'.join(lines), jpeg),
                         daemon=True).start()
        return Response({'ok': True}, status=status.HTTP_201_CREATED)
