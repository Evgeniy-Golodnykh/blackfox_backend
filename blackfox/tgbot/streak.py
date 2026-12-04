"""The streak's milestones: on the evening a client reaches 7, 14 or 30
days in a row in the norm, the bot congratulates them with the streak's
picture (share variant 19) and a button to share it. Once per milestone —
the log keeps it — and with the evening report's switch.
"""

from tgbot.digest import Message, app_button

TEXTS = {
    7: 'Целая неделя без срывов — отличное начало. Следующая цель — 14 '
       'дней.',
    14: 'Две недели без срывов — это уже привычка. Следующая цель — 30 '
        'дней.',
    30: 'Месяц без срывов — это уже образ жизни. Так держать!',
}


def streak_message(user, today):
    """The congratulations if today makes a milestone, else None."""

    from share.data import MILESTONES, build
    from tgbot.digest import days_word, norm_streak

    streak = norm_streak(user, today)
    if streak not in MILESTONES:
        return None
    title = f'🔥 {streak} {days_word(streak)} подряд в норме!'
    text = f'{title}\n{TEXTS[streak]}'
    share = f'/more/share?variant=19&date={today.isoformat()}'
    markup = {'inline_keyboard': [
        [app_button('📤 Поделиться в сторис', share)]]}
    picture = build(user, 19, {'date': today.isoformat()}, today)
    return Message(kind='streak', text=text, caption=text, markup=markup,
                   share=picture)
