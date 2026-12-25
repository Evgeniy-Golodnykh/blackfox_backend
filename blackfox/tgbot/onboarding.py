"""What the bot says when someone arrives, links, asks for /help, and when
their coach creates the plan. Texts in one place, so they're easy to edit.

A client's reports start switched on when Telegram is linked the first
time: the evening report works without a plan (food logged in the app or
FatSecret is enough). A coach's start switched off — they get their own
messages, not a client's.
"""

import logging
import threading

from django.conf import settings

from tgbot.models import NotificationSettings, TelegramAccount

logger = logging.getLogger(__name__)

ENABLE_REPORTS = 'enable_reports'

WHAT_I_SEND = (
    'Что я присылаю:\n'
    '• утром — чек-ин за 10 секунд и урок курса питания\n'
    '• 20:00 — напоминание, если что-то забыто\n'
    '• 20:30 — получилось ли действие из урока\n'
    '• 21:00 — отчёт за день: калории, БЖУ, серия\n'
    '• понедельник, 10:00 — итоги недели и вес\n'
    '• по расписанию — тренировка дня и приём добавок, если они есть\n'
    'Время и что присылать — в настройках приложения. Выключить всё — /stop.'
)


def app_url(path):
    return f"{settings.APP_BASE_URL.rstrip('/')}{path}"


def web_app(text, path):
    return {'text': text, 'web_app': {'url': app_url(path)}}


def keyboard(*rows):
    return {'inline_keyboard': [list(row) for row in rows]}


def enable_button():
    return {'text': 'Включить отчёты', 'callback_data': ENABLE_REPORTS}


def has_project(user):
    from training.models import Project

    return Project.objects.filter(user=user).exists()


def reports_on(user):
    prefs = NotificationSettings.objects.filter(user=user).first()
    return prefs is not None and any(
        getattr(prefs, flag) for flag in NotificationSettings.FLAGS
    )


def start_settings(user):
    """First link: a client's reports on, a coach's off (kept if already
    set)."""

    enabled = user.role == user.Roles.USER
    NotificationSettings.objects.get_or_create(
        user=user,
        defaults={flag: enabled for flag in NotificationSettings.FLAGS},
    )


def set_reports(user, enabled):
    NotificationSettings.objects.update_or_create(
        user=user,
        defaults={flag: enabled for flag in NotificationSettings.FLAGS},
    )


# ----- messages: (text, reply_markup) ---------------------------------------

def welcome():
    """/start from someone whose Telegram isn't linked to an account."""

    return (
        'Привет! Я бот BFN 🦊\n\n'
        'BFN — питание и тренировки с тренером или самостоятельно. '
        'Вечером присылаю отчёт за день, по понедельникам — итоги недели.'
        '\n\nС чего начнём?\n'
        '• Подобрать тренера — анкета за 3 минуты, тренер составит план '
        'питания.\n'
        '• Слежу за питанием сам — дневник и нормы КБЖУ под вашу цель.\n'
        '• Программа тренировок — Hyrox, CrossFit, бег и другие, по дням.\n'
        '• Я тренер — ведите клиентов и выкладывайте свои программы.\n\n'
        'Уже есть аккаунт — войдите, и Telegram подключится сам.',
        keyboard([web_app('Подобрать тренера', '/questionnaire')],
                 [web_app('Слежу за питанием сам', '/signup?role=user')],
                 [web_app('Программа тренировок',
                          '/signup?role=user&goal=programs')],
                 [web_app('Я тренер', '/signup?role=coach')],
                 [web_app('Войти', '/login')]),
    )


FIRST_STEPS_CLIENT = (
    'С чего начать:\n'
    '1. Вносите еду — в приложении или в FatSecret. Вечером пришлю отчёт.\n'
    '2. Утром — чек-ин за 10 секунд.\n'
    '3. Начните «Курс питания» — урок в день, 5 минут.'
)
FIRST_WEEK_COACH = (
    '3 шага на первую неделю:\n'
    '1. Заполните профиль тренера — его видят клиенты.\n'
    '2. Пригласите первого клиента ссылкой из «Мои клиенты».\n'
    '3. Составьте ему план и пишите комментарии к дням — он увидит их в '
    'вечернем отчёте.\n\n'
    'Я напишу, когда придёт новый клиент или анкета.'
)
FIRST_WEEK_PROGRAMS = (
    '3 шага на первую неделю:\n'
    '1. Откройте «Программы» — там цифры и что требует внимания.\n'
    '2. Скачайте шаблон и загрузите первый блок тренировок — или создайте '
    'свою программу и отправьте на проверку.\n'
    '3. В «Участниках» после оплаты откройте человеку доступ.\n\n'
    'Я напишу о новых участниках и когда заканчиваются расписанные '
    'тренировки.'
)


def linked_staff(user, name):
    """A coach: what to do first, by what they lead."""

    from programs.staff import duties_of

    duties = duties_of(user) or {}
    programs_only = duties.get('programs') and not duties.get('nutrition')
    text = FIRST_WEEK_PROGRAMS if programs_only else FIRST_WEEK_COACH
    path, label = (('/programs', 'Мои программы') if programs_only
                   else ('/clients', 'Мои клиенты'))
    return (f'Готово, {name}! Telegram подключён к BFN.\n\n{text}',
            keyboard([web_app(label, path)]))


def linked(user):
    """Right after linking (from the bot or the app): short — what to do
    first. The full schedule is in /help."""

    name = (user.first_name or '').strip() or user.username
    if user.role != user.Roles.USER:
        return linked_staff(user, name)
    lines = [f'Готово, {name}! Telegram подключён к BFN 🦊', '',
             FIRST_STEPS_CLIENT, '',
             'Тренер посмотрит вашу анкету и напишет вам.']
    rows = [[web_app('Открыть BFN', '/stats')],
            [web_app('Начать курс', '/learn')]]
    if not reports_on(user):
        lines += ['', 'Отчёты сейчас выключены — включить?']
        rows.insert(0, [enable_button()])
    lines += ['', 'Что и когда я присылаю — /help.']
    return '\n'.join(lines), keyboard(*rows)


def help_text(user=None):
    lines = [
        'Я бот BFN.', '', WHAT_I_SEND, '',
        'Команды:',
        '/start — подключиться или снова включить отчёты',
        '/stop — выключить все отчёты и напоминания',
        '/help — это сообщение',
    ]
    if user is None:
        return '\n'.join(lines), keyboard([web_app('Войти', '/login')])
    return '\n'.join(lines), keyboard([web_app('Настройки', '/settings')])


def plan_ready(user):
    """The coach created the plan."""

    if reports_on(user):
        return (
            'Тренер составил ваш план 🎯\n\n'
            'Цифры на «Сегодня» и вечерний отчёт теперь по нему.',
            keyboard([web_app('Открыть план', '/stats')]),
        )
    return (
        'Тренер составил ваш план 🎯\n\n'
        'Включить отчёты и напоминания в Telegram? Вечером пришлю, как '
        'прошёл день, по понедельникам — итоги недели.',
        keyboard([enable_button()], [web_app('Открыть план', '/stats')]),
    )


def reports_enabled():
    return (
        'Отчёты включены ✅ Первый придёт сегодня в 21:00, если за день '
        'будет внесена еда. Время и что присылать — в настройках приложения.',
        keyboard([web_app('Настройки', '/settings')]),
    )


# ----- sending outside a webhook answer -----------------------------------

def send_later(user, build):
    """Send build(user) to the user's chat in the background, after the
    current transaction — never slows down or breaks the request."""

    from django.db import transaction

    from tgbot.telegram_api import send_message

    def send():
        account = TelegramAccount.objects.filter(user=user,
                                                 user__is_active=True,
                                                 can_write=True).first()
        if account is None:
            return
        try:
            text, markup = build(user)
            send_message(account.telegram_id, text, markup=markup)
        except Exception as err:
            logger.warning('Bot message to %s failed: %s', user.pk,
                           type(err).__name__)

    transaction.on_commit(
        lambda: threading.Thread(target=send, daemon=True).start(),
    )
