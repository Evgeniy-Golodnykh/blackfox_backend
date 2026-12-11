"""How a coach and a client reach each other: a Telegram handle (from the
linked bot account, else from the questionnaire's «Telegram или телефон»)
or a phone number. Only what the person gave us — nothing is guessed."""

import re

HANDLE = re.compile(r'^@?([A-Za-z][A-Za-z0-9_]{4,31})$')
T_ME = re.compile(
    r'(?:https?://)?t(?:elegram)?\.me/([A-Za-z][A-Za-z0-9_]{4,31})')
PHONE_DIGITS = 10


def parse_contact(text):
    """«@anna_fit», «t.me/anna_fit», «+7 999 123-45-67» →
    {'telegram': 'anna_fit' | None, 'phone': '+79991234567' | None}."""

    text = str(text or '').strip()
    match = HANDLE.match(text) or T_ME.search(text)
    if match:
        return {'telegram': match.group(1), 'phone': None}
    digits = re.sub(r'\D', '', text)
    if len(digits) >= PHONE_DIGITS:
        if len(digits) == 11 and digits[0] == '8':
            digits = '7' + digits[1:]
        return {'telegram': None, 'phone': f'+{digits}'}
    return {'telegram': None, 'phone': None}


def telegram_handles(user_ids):
    """{user id: Telegram username} for those whose bot account has one."""

    from tgbot.models import TelegramAccount

    return {
        user_id: username
        for user_id, username in TelegramAccount.objects.filter(
            user_id__in=user_ids).exclude(username='').values_list(
            'user_id', 'username')
    }


def contacts_of(user_ids):
    """{user id: {'telegram', 'phone'}}: the bot account first, then the
    latest questionnaire's contact."""

    from questionnaire.models import Questionnaire

    latest = {}
    for user_id, answers in Questionnaire.objects.filter(
            user_id__in=user_ids).order_by('created_at').values_list(
            'user_id', 'answers'):
        latest[user_id] = (answers or {}).get('contact')
    handles = telegram_handles(user_ids)
    result = {}
    for user_id in user_ids:
        contact = parse_contact(latest.get(user_id))
        if handles.get(user_id):
            contact['telegram'] = handles[user_id]
        result[user_id] = contact
    return result
