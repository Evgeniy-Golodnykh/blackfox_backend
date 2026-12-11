"""«Советы дня» on the app's «Сегодня»: up to three facts fitted to the
client's last week (the same situations the bot's facts use), one per
topic. The pick holds for the whole day and changes the next; a fact the
bot already sent today isn't repeated. With nothing to fit, one fact of
the day for everyone."""

from tgbot.facts import KIND, ORDER, TOPICS, fact

LIMIT = 3

TAGS = {
    'calories': 'Калории',
    'counting': 'Дневник',
    'protein': 'Белок',
    'carbs': 'Углеводы',
    'fiber': 'Клетчатка',
    'fats': 'Жиры',
    'weight': 'Вес',
    'plateau': 'Плато',
    'training': 'Тренировки',
    'supplements': 'Добавки',
    'alcohol': 'Алкоголь',
    'sleep': 'Сон',
    'habits': 'Привычки',
    'health': 'Здоровье',
}


def sent_today(user, today):
    from tgbot.models import NotificationLog

    return set(NotificationLog.objects.filter(
        user=user, kind=KIND, date=today,
    ).values_list('detail', flat=True))


def first_fresh(keys, start, skip):
    """The first of `keys` from `start` on (round the end) not in
    `skip`; `keys[start]` if all are."""

    for j in range(len(keys)):
        key = keys[(start + j) % len(keys)]
        if key not in skip:
            return key
    return keys[start % len(keys)]


def tip(key, reason):
    title, text = fact(key)
    topic = key.rpartition('-')[0]
    return {'key': key, 'topic': topic, 'tag': TAGS.get(topic, ''),
            'reason': reason, 'title': title, 'text': text}


def day_tips(user, today):
    from tgbot.situations import situations

    skip = sent_today(user, today)
    day = today.toordinal()
    tips, topics = [], set()
    for topic, reason in situations(user, today):
        if topic in topics or topic not in TOPICS:
            continue
        topics.add(topic)
        keys = [f'{topic}-{n}' for n in range(1, len(TOPICS[topic]) + 1)]
        tips.append(tip(first_fresh(keys, day, skip), reason))
        if len(tips) == LIMIT:
            break
    if not tips:
        tips.append(tip(first_fresh(ORDER, day, skip), None))
    return tips
