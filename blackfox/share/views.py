"""«Поделиться»: pictures of a person's results for Instagram stories.

    GET  share/options/        what there is to share (dates, weeks, …)
    GET  share/image/?variant=1&date=…   the PNG, for the preview
    POST share/link/   {variant, …}  a link that works without signing in
                                     for 30 minutes — Telegram's «save
                                     file» and the browser download use it
    GET  share/file/<token>/   the PNG by that link
    POST share/send/   {variant, …}  the bot sends the PNG to the chat as a
                                     file (keeps the transparent background)
"""

from hashlib import sha256

from django.contrib.auth import get_user_model
from django.core import signing
from django.http import HttpResponse
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from course.progress import local_today

from .data import build, options
from .render import render

PARAMS = ('date', 'weeks', 'log', 'program', 'day', 'before', 'after',
          'pose', 'kind', 'start', 'medal', 'sessions', 'hidden',
          'preview', 'surface', 'sensor')
# Whole pictures with the client's photos, not stickers.
STORY_VARIANTS = (21, 22, 24)
LINK_SALT = 'share-file'
LINK_SECONDS = 30 * 60


def params_of(source):
    try:
        variant = int(source.get('variant'))
    except (TypeError, ValueError):
        variant = 0
    params = {key: str(source[key]) for key in PARAMS
              if source.get(key) not in (None, '')}
    # Explicitly clearing the selection must never export the full week.
    if 'sessions' in source and 'sessions' not in params:
        params['sessions'] = ''
    return variant, params


def picture(user, variant, params):
    """(png, None) or (None, an error Response)."""

    try:
        data = build(user, variant, params, local_today(user))
    except ValueError:
        return None, Response({'detail': 'Нет такого варианта.'},
                              status=status.HTTP_400_BAD_REQUEST)
    if data is None:
        return None, Response({'detail': 'Пока нечем поделиться: нет '
                               'данных за этот период.'},
                              status=status.HTTP_404_NOT_FOUND)
    surface = params.get('surface')
    if surface in ('air', 'ink', 'smoke', 'black', 'mist'):
        data['surface'] = surface
    png = render(data)
    if png is None:
        return None, Response({'detail': 'Не получилось нарисовать '
                               'картинку. Попробуйте ещё раз.'},
                              status=status.HTTP_503_SERVICE_UNAVAILABLE)
    if params.get('preview') and params['preview'] != sha256(png).hexdigest():
        return None, Response({'detail': 'Картинка изменилась. Обновите '
                               'предпросмотр.'}, status=409)
    return png, None


def png_response(png, variant, download=False):
    response = HttpResponse(png, content_type='image/png')
    response['Cache-Control'] = 'private, no-store'
    response['X-BFN-Preview'] = sha256(png).hexdigest()
    if download:
        response['Content-Disposition'] = (
            f'attachment; filename="blackfox-{variant}.png"')
    return response


class OptionsView(APIView):

    def get(self, request):
        return Response(options(request.user, local_today(request.user)))


class ImageView(APIView):

    def get(self, request):
        variant, params = params_of(request.query_params)
        png, error = picture(request.user, variant, params)
        return error or png_response(png, variant)


class LinkView(APIView):

    def post(self, request):
        variant, params = params_of(request.data)
        from users.milestones import record

        record(request.user, 'share',
               f'{variant}:{local_today(request.user)}')
        token = signing.dumps({'u': request.user.pk, 'v': variant,
                               'p': params}, salt=LINK_SALT)
        url = request.build_absolute_uri(f'/api/share/file/{token}/')
        return Response({'url': url, 'name': f'blackfox-{variant}.png'})


class FileView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request, token):
        try:
            signed = signing.loads(token, salt=LINK_SALT,
                                   max_age=LINK_SECONDS)
        except signing.BadSignature:
            return Response({'detail': 'Ссылка устарела.'},
                            status=status.HTTP_410_GONE)
        user = get_user_model().objects.filter(pk=signed['u']).first()
        if user is None:
            return Response(status=status.HTTP_410_GONE)
        png, error = picture(user, signed['v'], signed['p'])
        return error or png_response(png, signed['v'], download=True)


class SendView(APIView):
    throttle_scope = 'share_send'
    throttle_classes = (ScopedRateThrottle,)

    def post(self, request):
        from tgbot.telegram_api import SENT, send_document

        account = getattr(request.user, 'telegram', None)
        if account is None or not account.can_write:
            return Response({'detail': 'Telegram не привязан: откройте '
                             'приложение из бота.'},
                            status=status.HTTP_409_CONFLICT)
        variant, params = params_of(request.data)
        png, error = picture(request.user, variant, params)
        if error:
            return error
        caption = ('Ваша картинка для сторис — отметьте '
                   '@blackfox_nutrition 🦊' if variant in STORY_VARIANTS else
                   'Ваша картинка для сторис. Сохраните её и наложите на '
                   'своё фото — отметьте @blackfox_nutrition 🦊')
        sent = send_document(account.telegram_id, png,
                             f'blackfox-{variant}.png', caption)
        if sent != SENT:
            return Response({'detail': 'Бот не смог отправить картинку. '
                             'Попробуйте ещё раз.'},
                            status=status.HTTP_502_BAD_GATEWAY)
        return Response({'sent': True})
