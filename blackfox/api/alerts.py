"""Errors to the admins' Telegram: a server crash (a 500, anything logged
as an error) or a crash in someone's app, with the page and what led to it.

The same error at most once in 10 minutes (the repeats are counted and
named in the next one), sent in the background so it never slows or
breaks the request that failed. No request bodies, no query strings,
no e-mails: the user is a profile name, id and role."""

import hashlib
import logging
import threading
import traceback

from django.conf import settings
from django.core.cache import cache
from django.db import close_old_connections

QUIET_SECONDS = 600
LIMIT = 3500  # Telegram's message limit is 4096

_local = threading.local()


def admin_chats():
    """The owner's chat, where new applications and feedback already go
    (TELEGRAM_NOTIFY_CHAT_ID)."""

    chat = settings.TELEGRAM_NOTIFY_CHAT_ID
    return [chat] if chat else []


def first_time(key):
    """True for the first of a burst; later ones only add to the count.
    Returns (send, repeats since the last one sent)."""

    digest = hashlib.sha1(key.encode()).hexdigest()[:16]
    quiet, count = f'alert-quiet-{digest}', f'alert-count-{digest}'
    if cache.add(quiet, True, QUIET_SECONDS):
        repeats = cache.get(count, 0)
        cache.delete(count)
        return True, repeats
    try:
        cache.incr(count)
    except ValueError:
        cache.set(count, 1, QUIET_SECONDS * 6)
    return False, 0


def send(text):
    from tgbot.telegram_api import send_message

    _local.sending = True
    try:
        for chat in admin_chats():
            send_message(chat, text[:LIMIT])
    finally:
        _local.sending = False
        close_old_connections()  # in case a send ever touches the db


def alert(key, text):
    """Send `text` to the admins unless the same `key` went out lately."""

    if not settings.TELEGRAM_BOT_TOKEN or getattr(_local, 'sending', False):
        return
    try:
        go, repeats = first_time(key)
    except Exception:  # a broken cache must not hide the error itself
        go, repeats = True, 0
    if not go:
        return
    if repeats:
        text += f'\n\n(за прошлые 10 мин ещё {repeats} раз)'
    threading.Thread(target=send, args=(text,), daemon=True).start()


def where_in_our_code(tb):
    """The deepest frame in this project's code: «users/views.py:42 in
    create»; site-packages frames say little."""

    frames = traceback.extract_tb(tb)
    ours = [f for f in frames if 'site-packages' not in f.filename]
    frame = (ours or frames or [None])[-1]
    if frame is None:
        return ''
    path = frame.filename.split('/blackfox/', 1)[-1]
    return f'{path}:{frame.lineno} в {frame.name}'


def who(user):
    if user is None or not getattr(user, 'is_authenticated', False):
        return 'не вошёл'
    name = ' '.join(f"{getattr(user, 'first_name', '')} "
                    f"{getattr(user, 'last_name', '')}".split())
    identity = f'id {user.pk}, {user.role}'
    return f'{name} · {identity}' if name else identity


class TelegramErrorHandler(logging.Handler):
    """ERROR records (Django's 500s, errors logged anywhere) → alert()."""

    def __init__(self):
        super().__init__(level=logging.ERROR)

    def emit(self, record):
        try:
            self.alert(record)
        except Exception:
            pass  # reporting must never raise

    def alert(self, record):
        if getattr(_local, 'sending', False):
            return
        lines = ['⚠️ Ошибка на сервере']
        request = getattr(record, 'request', None)
        if request is not None:
            lines.append(f'{request.method} {request.path}')
            user = getattr(request, 'user', None)
            lines.append(f'Пользователь: {who(user)}')
        exc_type, exc, tb = record.exc_info or (None, None, None)
        if exc_type is not None:
            lines.append(f'{exc_type.__name__}: {str(exc)[:300]}')
            place = where_in_our_code(tb)
            if place:
                lines.append(place)
            key = f'server|{exc_type.__name__}|{place}'
        else:
            message = record.getMessage()[:300]
            lines.append(message)
            key = f'server|{record.name}|{message[:80]}'
        alert(key, '\n'.join(lines))
