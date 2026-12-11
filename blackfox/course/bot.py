"""The course in the bot: the morning lesson («Первые 14 дней · урок 3 из
14», then «Дальше · урок 17 из 40») with a button to read it, and in the
evening «Получилось?» about the action of the lesson read that day."""

from datetime import datetime, time, timedelta

from course.models import ActionCheck, Enrollment, Lesson, LessonRead
from course.progress import current_day, zone_of

# «Первые 14 дней» — the first part; the rest is «Дальше».
FIRST_PART = 14
CHECK_KIND = 'lesson_check'
PREFIX = 'lesson'
DONE, SKIPPED = 'done', 'skip'

# After the last lesson's day, unread ones are still sent for a week.
CATCH_UP_DAYS = 7


def lesson_message(user, local_date):
    """The earliest lesson whose day has come and that isn't read yet, or
    None (not on the course, bot lessons off, everything due is read —
    also when they read ahead)."""

    from tgbot.digest import Message

    enrollment = Enrollment.objects.filter(user=user,
                                           bot_lessons=True).first()
    if enrollment is None:
        return None
    day = current_day(enrollment, local_date)
    total = Lesson.objects.filter(is_published=True).count()
    if day > total + CATCH_UP_DAYS:
        return None  # the course is long over — no more nudges
    read = LessonRead.objects.filter(user=user).values_list('lesson_id',
                                                            flat=True)
    lesson = (Lesson.objects.filter(is_published=True, day__lte=day)
              .exclude(pk__in=read).order_by('day').first())
    if lesson is None:
        return None
    return Message(
        kind='lesson',
        text=(f'📘 {heading(lesson.day, total)}\n'
              f'{lesson.title}\n\n'
              f'{lesson.summary}\n\n'
              f'Действие на сегодня: {lesson.action}'),
        button=('Читать урок', f'/learn/{lesson.day}'),
    )


def heading(day, total):
    if day <= FIRST_PART:
        return f'Первые 14 дней · урок {day} из {min(total, FIRST_PART)}'
    return f'Дальше · урок {day} из {total}'


def check_message(user, local_date):
    """«Получилось?» about the action of a lesson read today (the latest),
    or None: bot lessons off, nothing read today, already answered, or the
    action is «nothing to do»."""

    from tgbot.digest import Message

    if not Enrollment.objects.filter(user=user, bot_lessons=True).exists():
        return None
    zone = zone_of(user)
    start = zone.localize(datetime.combine(local_date, time.min))
    read = (LessonRead.objects
            .filter(user=user, read_at__gte=start,
                    read_at__lt=start + timedelta(days=1),
                    lesson__is_published=True, lesson__check_action=True)
            .exclude(lesson__action_checks__user=user)
            .select_related('lesson').order_by('-lesson__day').first())
    if read is None:
        return None
    lesson = read.lesson
    return Message(
        kind=CHECK_KIND,
        text=(f'Действие дня из урока «{lesson.title}»:\n'
              f'{lesson.action}\n\nПолучилось?'),
        markup={'inline_keyboard': [[
            {'text': '✓ Получилось',
             'callback_data': f'{PREFIX}:{DONE}:{lesson.day}'},
            {'text': 'Не сегодня',
             'callback_data': f'{PREFIX}:{SKIPPED}:{lesson.day}'},
        ]]},
        detail=str(lesson.day),
    )


def handle(user, data):
    """A tap on «Получилось» / «Не сегодня»: (the toast, the new message
    text), or None for a broken button."""

    parts = data.split(':')
    if len(parts) != 3 or parts[1] not in (DONE, SKIPPED):
        return None
    lesson = Lesson.objects.filter(day=parts[2] if parts[2].isdigit()
                                   else -1).first()
    if lesson is None:
        return None
    done = parts[1] == DONE
    ActionCheck.objects.update_or_create(user=user, lesson=lesson,
                                         defaults={'done': done})
    if done:
        return ('Отмечено', f'✓ Получилось: {lesson.action}\n\n'
                            'Так и складываются привычки.')
    return ('Ничего страшного', f'Не сегодня: {lesson.action}\n\n'
                                'Один пропуск почти не мешает. '
                                'Попробуйте завтра.')
