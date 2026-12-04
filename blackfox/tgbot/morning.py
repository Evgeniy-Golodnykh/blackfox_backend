"""One «Доброе утро» instead of three messages.

When the check-in nudge, today's workout and the morning supplements are
due at the same run (by default all at 08:00), they go as one message
with the buttons «Чек-ин», «Тренировка дня» and «БАД принял». A tap on
«БАД принял» ticks the supplements and edits only that part of the text.
"""

from dataclasses import replace

from tgbot.telegram_api import web_app_button

MORNING_KINDS = ('checkin', 'workout', 'supp_morning')
PREFIX = 'suppm'
SUPP_HEAD = '💊 Добавки утром:'


def app_button(text, path):
    return web_app_button(text, path)['inline_keyboard'][0][0]


def body(message):
    """The text after the message's first line(s): its details."""

    parts = message.text.split('\n\n', 1)
    return parts[1] if len(parts) > 1 else ''


def greeting(user):
    name = (getattr(user, 'first_name', '') or '').strip()
    return f'☀️ Доброе утро, {name}!' if name else '☀️ Доброе утро!'


def compose(messages, user=None):
    """The merged Message for 2+ morning messages (any order)."""

    by_kind = {message.kind: message for message in messages}
    sections = [greeting(user)]
    links, ticks = [], []
    if 'checkin' in by_kind:
        sections.append('📝 Чек-ин за 10 секунд: сон, бодрость, стресс, '
                        'голод.')
        links.append(app_button('📝 Чек-ин', by_kind['checkin'].button[1]))
    workout = by_kind.get('workout')
    if workout:
        sections.append(workout.text.split('\n\n', 1)[0])
        links.append(app_button('🏋️ Тренировка дня', workout.button[1]))
    supplements = by_kind.get('supp_morning')
    if supplements:
        sections.append(f'{SUPP_HEAD}\n{body(supplements)}')
        taken = supplements.markup['inline_keyboard'][0][0]['callback_data']
        ticks.append({'text': '✅ БАД принял',
                      'callback_data': taken.replace('supp:', f'{PREFIX}:',
                                                     1)})
    first = messages[0]
    kinds = [message.kind for message in messages]
    return replace(
        first, kind=kinds[0], also=tuple(kinds[1:]),
        text='\n\n'.join(sections), button=None, caption=None,
        card_date=None,
        markup={'inline_keyboard': [row for row in (links, ticks) if row]},
    )


def merge(due, user=None):
    """[(Message, log date)] with the morning ones, if 2+, as one."""

    morning = [item for item in due if item[0].kind in MORNING_KINDS]
    if len(morning) < 2:
        return due
    rest = [item for item in due if item[0].kind not in MORNING_KINDS]
    merged = compose([message for message, _ in morning], user)
    return [(merged, morning[0][1]), *rest]


def handle(user, data, message):
    """A tap on «БАД принял» under the morning message: (answer, new text,
    new markup) or None if the tap isn't ours."""

    from supplements.bot import handle as tick

    if not data.startswith(f'{PREFIX}:'):
        return None
    done = tick(user, data.replace(f'{PREFIX}:', 'supp:', 1))
    if done is None:
        return None
    word = done[0]
    text = str(message.get('text') or '')
    text = text.replace(SUPP_HEAD, f'💊 Добавки утром · {word}', 1)
    rows = (message.get('reply_markup') or {}).get('inline_keyboard') or []
    rows = [[button for button in row
             if not str(button.get('callback_data', '')).startswith(PREFIX)]
            for row in rows]
    rows = [row for row in rows if row]
    return word, text, ({'inline_keyboard': rows} if rows else None)
