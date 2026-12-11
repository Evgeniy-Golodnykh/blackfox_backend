"""Send the bot's «Ваши итоги за … готовы» once, ahead of time, to the
admins: to see the text, the picture and the button in Telegram before
the clients get it. Logs nothing, so the real note still goes on its day.

    python manage.py recap_preview  # the year's, else last month's
    python manage.py recap_preview --to anna --client boris --day 2027-01-01
"""

from datetime import date

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Q

from recap.bot import note, ready_message
from tgbot.models import TelegramAccount
from tgbot.scheduler import send
from tgbot.telegram_api import send_message

User = get_user_model()
# What the preview shows when no client has a recap yet.
SAMPLE = {
    'kind': 'year', 'start': '2026-01-01', 'head': 'Итоги года',
    'title': '2026 год', 'weight': -9.8, 'weightFrom': 92.4,
    'weightTo': 82.6, 'normPct': 71, 'logged': 214, 'loggedWord': 'дней',
    'streak': 19, 'streakWord': 'дней',
}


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
        try:
            self.preview(options)
        except CommandError as err:
            # The run's log isn't always at hand: say why in the admin chat.
            chat_id = settings.TELEGRAM_NOTIFY_CHAT_ID
            if chat_id:
                send_message(chat_id, f'Пробное «Итоги готовы» не ушло: {err}')
            raise

    def preview(self, options):
        today = date.today()
        # The year's note, else last month's (opened on the 1st).
        days = ([date.fromisoformat(options['day'])] if options['day']
                else [date(today.year, 12, 15), today.replace(day=1)])
        accounts = TelegramAccount.objects.select_related('user')
        if options['to']:
            accounts = accounts.filter(user__username__in=options['to'])
        else:
            accounts = accounts.filter(Q(user__role=User.Roles.ADMIN)
                                       | Q(user__is_superuser=True))
        if not accounts:
            raise CommandError('нет админов с привязанным Telegram')

        day, client, message = self.message(options['client'], days)
        whose = (f'Цифры — клиента {client.username}.' if client else
                 'Цифры примерные: ни у кого пока нет нужных дней в '
                 'дневнике.')
        intro = (f'Пробное сообщение: так бот напишет клиентам '
                 f'{day:%d.%m}. {whose}')
        for account in accounts:
            send_message(account.telegram_id, intro)
            result = send(account, message, renderer=True)
            self.stdout.write(f'{account.user.username}: {result}')

    def message(self, username, days):
        if username:
            clients = User.objects.filter(username=username)
        else:
            clients = (User.objects.filter(role=User.Roles.USER)
                       .annotate(diary=Count('food_diary'))
                       .order_by('-diary')[:20])
        for day in days:
            for client in clients:
                message = ready_message(client, day, set())
                if message is not None:
                    return day, client, message
        # No one has enough in the diary yet: the year's with sample numbers.
        return days[0], None, note('year', date(days[0].year, 1, 1), SAMPLE)
