"""Send the bot's «Ваши итоги за … готовы» once, ahead of time, to the
admins: to see the text, the picture and the button in Telegram before
the clients get it. Logs nothing, so the real note still goes on its day.

    python manage.py recap_preview                 # the year's, to admins
    python manage.py recap_preview --to anna --client boris --day 2027-01-01
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count

from recap.bot import ready_message
from tgbot.models import TelegramAccount
from tgbot.scheduler import send
from tgbot.telegram_api import send_message

User = get_user_model()


class Command(BaseCommand):
    help = 'Send the «Итоги готовы» note once to the admins, as a preview.'

    def add_arguments(self, parser):
        parser.add_argument('--to', action='append', dest='to',
                            help='usernames to send to (default: admins '
                                 'with Telegram linked)')
        parser.add_argument('--client', help="whose numbers (default: the "
                                             "client with the most diary)")
        parser.add_argument('--day', help='the day it would go, YYYY-MM-DD '
                                          '(default: 15 December)')

    def handle(self, *args, **options):
        today = date.today()
        day = (date.fromisoformat(options['day']) if options['day']
               else date(today.year, 12, 15))
        accounts = TelegramAccount.objects.select_related('user')
        if options['to']:
            accounts = accounts.filter(user__username__in=options['to'])
        else:
            accounts = accounts.filter(user__is_superuser=True)
        if not accounts:
            raise CommandError('no one to send to: no Telegram linked')

        client, message = self.message(options['client'], day)
        note = (f'Пробное сообщение: так бот напишет клиентам {day:%d.%m}. '
                f'Цифры — клиента {client.username}.')
        for account in accounts:
            send_message(account.telegram_id, note)
            result = send(account, message, renderer=True)
            self.stdout.write(f'{account.user.username}: {result}')

    def message(self, username, day):
        if username:
            clients = User.objects.filter(username=username)
        else:
            clients = (User.objects.filter(role=User.Roles.USER)
                       .annotate(days=Count('food_diary'))
                       .order_by('-days')[:20])
        for client in clients:
            message = ready_message(client, day, set())
            if message is not None:
                return client, message
        raise CommandError(f'no recap opens on {day} for '
                           f'{username or "the top clients"}')
