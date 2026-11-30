"""The morning workout in the bot: «Hyrox · день 4» with a button that
opens it in the app. Nothing on rest days, nothing once it's done, and
nothing for a day behind the subscription."""

from programs.access import current_day, day_state
from programs.models import ProgramDay, ProgramEnrollment, WorkoutLog


def workout_message(user, local_date):
    """Today's open, not yet logged workout of the user's programs (the
    most recently started first), or None."""

    from tgbot.digest import Message

    enrollments = (ProgramEnrollment.objects
                   .select_related('program', 'program__schedule')
                   .filter(user=user, program__is_published=True)
                   .order_by('-started_on'))
    for enrollment in enrollments:
        day = current_day(enrollment, local_date)
        row = ProgramDay.objects.filter(program=enrollment.program,
                                        day=day).first()
        if row is None or day_state(day, enrollment, local_date) != 'open':
            continue
        if WorkoutLog.objects.filter(user=user, day=row).exists():
            continue
        slug = enrollment.program.slug
        return Message(
            kind='workout',
            text=(f'🏋️ {enrollment.program.title} · день {day}\n'
                  f'{row.title}\n\n'
                  'Тренировка на сегодня ждёт в приложении. Выбери '
                  'вариант — лёгкий, базовый или сложный — и запиши '
                  'результат в дневник.'),
            button=('Открыть тренировку',
                    f'/more/online-programs/{slug}/{slug}/days/{day}'),
        )
    return None


def tell_authors(program, text):
    """A message to the program's coaches in the bot, in the background
    (a request mustn't wait for Telegram). Returns how many."""

    import logging
    import threading

    from tgbot.models import TelegramAccount
    from tgbot.telegram_api import send_message

    chats = list(TelegramAccount.objects.filter(
        user__authored_programs__program=program, user__is_active=True,
        can_write=True).values_list('telegram_id', flat=True))

    def send():
        for chat in chats:
            try:
                send_message(chat, text, button=('Мои программы',
                                                 '/programs'))
            except Exception as err:
                logging.getLogger(__name__).warning(
                    'Program author message failed: %s', type(err).__name__)

    if chats:
        threading.Thread(target=send, daemon=True).start()
    return len(chats)


def tell_admin(text):
    """The admins' chat (TELEGRAM_NOTIFY_CHAT_ID), in the background."""

    import threading

    from django.conf import settings

    from tgbot.telegram_api import send_message

    chat = settings.TELEGRAM_NOTIFY_CHAT_ID
    if chat:
        threading.Thread(target=send_message, args=(chat, text),
                         daemon=True).start()
