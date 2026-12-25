"""Supplement reminders in the bot: at each part of the day that has
something to take, one message — «Утро: витамин D 2000 МЕ, омега-3…» —
with «Принял всё» / «Пропустить» right under it and a button to the app.
A tap ticks them all for that day and the message says so."""

from datetime import date

from supplements.models import Slot, SupplementLog
from supplements.services import active, mark, settings_of

PREFIX = 'supp'
SLOT_TITLES = {
    Slot.MORNING: '☀️ Утро',
    Slot.DAY: '🍽 День',
    Slot.PRE: '🏋️ Перед тренировкой',
    Slot.EVENING: '🌙 Вечер',
}
TAKEN, SKIPPED = SupplementLog.Status.TAKEN, SupplementLog.Status.SKIPPED
APP_PATH = '/more/supplements'


def callback(status, slot, date):
    return f'{PREFIX}:{status}:{slot}:{date.isoformat()}'


def lines(items):
    return [f'• {item.name}' + (f' — {item.dose}' if item.dose else '')
            for item in items]


def pending(user, slot, date):
    """The slot's supplements not ticked yet that day."""

    items = active(user).filter(slot=slot)
    done = set(SupplementLog.objects.filter(
        item__in=items, date=date).values_list('item_id', flat=True))
    return [item for item in items if item.pk not in done]


def reminder(user, slot, date):
    """The Message for this part of the day, or None (nothing to take,
    or already ticked)."""

    from tgbot.digest import Message
    from tgbot.telegram_api import web_app_button

    items = pending(user, slot, date)
    if not items:
        return None
    open_app = web_app_button('Открыть приём', APP_PATH)['inline_keyboard'][0]
    taken = {'text': '✅ Принял всё',
             'callback_data': callback(TAKEN, slot, date)}
    skipped = {'text': 'Пропустить',
               'callback_data': callback(SKIPPED, slot, date)}
    markup = {'inline_keyboard': [[taken, skipped], open_app]}
    return Message(
        kind=f'supp_{slot}',
        text='\n'.join([f'{SLOT_TITLES[slot]} — время добавок', '',
                        *lines(items)]),
        markup=markup,
    )


def due_reminders(user, local, today, sent, is_due, parse_time):
    """For the scheduler: the reminders due now."""

    prefs = settings_of(user)
    if not prefs.reminders:
        return []
    due = []
    for slot in Slot.values:
        if (f'supp_{slot}', today) in sent:
            continue
        if not is_due(local, parse_time(prefs.time_of(slot))):
            continue
        message = reminder(user, slot, today)
        if message:
            due.append((message, today))
    return due


def handle(user, data):
    """A tap on «Принял всё» / «Пропустить»: (the answer to show, the new
    text of the message) or None if it isn't ours."""

    parts = data.split(':')
    if len(parts) != 4 or parts[0] != PREFIX:
        return None
    _, status, slot, raw = parts
    if status not in (TAKEN, SKIPPED) or slot not in Slot.values:
        return None
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        return None
    items = list(active(user).filter(slot=slot))
    mark(items, day, status)
    word = 'Принято ✅' if status == TAKEN else 'Пропущено'
    text = '\n'.join([f'{SLOT_TITLES[slot]} · {word}', '', *lines(items)])
    return word, text


def recommendation_message(item):
    """«Тренер рекомендует» — sent to the client when the coach offers a
    supplement; the answer is in the app."""

    coach = item.recommended_by
    who = (' '.join(p for p in (coach.first_name, coach.last_name) if p)
           if coach else '') or 'Тренер'
    lines = [f'💊 {who} рекомендует: {item.name}'
             + (f' — {item.dose}' if item.dose else '')]
    if item.comment:
        lines += ['', f'«{item.comment}»']
    lines += ['', 'Добавьте в свой приём в приложении — бот будет '
                  'напоминать вовремя.']
    return '\n'.join(lines)


def tell_client(item):
    """In the background: a request mustn't wait for Telegram."""

    import logging
    import threading

    from tgbot.models import TelegramAccount
    from tgbot.telegram_api import send_message

    account = TelegramAccount.objects.filter(user=item.user,
                                             user__is_active=True,
                                             can_write=True).first()
    if account is None:
        return
    text = recommendation_message(item)

    def send():
        try:
            send_message(account.telegram_id, text,
                         button=('Открыть приём', APP_PATH))
        except Exception as err:
            logging.getLogger(__name__).warning(
                'Supplement recommendation for %s failed: %s',
                item.user_id, type(err).__name__)

    threading.Thread(target=send, daemon=True).start()
