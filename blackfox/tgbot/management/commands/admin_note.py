"""Send the text on stdin to the admin chat as a monospaced block: for
reports of jobs whose log is out of reach (the server check).

    df -h / | python manage.py admin_note --title 'Сервер'
"""

import html
import sys

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from tgbot.telegram_api import send_message

LIMIT = 3900  # Telegram's message is 4096 characters


class Command(BaseCommand):
    help = 'Send stdin to the admin chat, monospaced.'

    def add_arguments(self, parser):
        parser.add_argument('--title', default='')

    def handle(self, *args, **options):
        chat_id = settings.TELEGRAM_NOTIFY_CHAT_ID
        if not chat_id:
            raise CommandError('TELEGRAM_NOTIFY_CHAT_ID is not set')
        text = sys.stdin.read().strip()[:LIMIT]
        title = options['title']
        body = (f'<b>{html.escape(title)}</b>\n' if title else '') + (
            f'<pre>{html.escape(text)}</pre>')
        self.stdout.write(str(send_message(chat_id, body, html=True)))
