"""Who gets what, now. Run every 10 minutes by cron (tgbot.cron).

For each client whose Telegram is linked and not blocked, in their own
time zone: the morning check-in nudge, the evening reminder (20:00), the
evening report (report_time) and the Monday summary (10:00). Each goes out
once: a NotificationLog row is written first, and a second run finds it.
"""

import logging
import time
from datetime import datetime, time as dtime, timedelta

import pytz
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from activity.sync import sync_activity
from tgbot import cards, coach_week, digest, morning, streak
from tgbot.card_render import CardRenderer
from tgbot.models import NotificationLog, NotificationSettings, TelegramAccount
from tgbot.telegram_api import BLOCKED, FAILED, send_message, send_photo
from training.models import FoodDiary, Project

logger = logging.getLogger(__name__)
User = get_user_model()

EVENING_REMINDER_AT = dtime(20, 0)
WEEKLY_AT = dtime(10, 0)
# «Первые 14 дней»: the day's lesson, after the morning check-in.
LESSON_AT = dtime(9, 0)
# «Получилось?» about the day's lesson action.
LESSON_CHECK_AT = dtime(20, 30)
WORKOUT_AT = dtime(8, 0)
# A program's access running out (programs/reminders.py).
ACCESS_AT = dtime(12, 0)
# «Фото прогресса»: the 1st of the month (checkins/photos.py).
PHOTO_AT = dtime(11, 0)
FACT_AT = dtime(13, 0)
# Sunday's «план на неделю»; gaining, «ещё один приём».
WEEK_PLAN_AT = dtime(18, 0)
GAIN_MEAL_AT = dtime(18, 0)
# «Итоги готовы» (recap/bot.py): the day a month's, quarter's… recap opens.
RECAP_AT = dtime(15, 0)
# A slot missed by more than this (server down) is skipped, not sent at
# night.
LATE_LIMIT = timedelta(hours=3)
PAUSE_BETWEEN_SENDS = 0.05  # well under Telegram's ~30 messages/second


def parse_time(value):
    hours, minutes = value.split(':')
    return dtime(int(hours), int(minutes))


def is_due(local_now, slot):
    start = local_now.replace(hour=slot.hour, minute=slot.minute, second=0,
                              microsecond=0)
    return start <= local_now < start + LATE_LIMIT


def local_now_for(prefs, now):
    try:
        zone = pytz.timezone(prefs.timezone)
    except pytz.UnknownTimeZoneError:
        zone = pytz.timezone('Europe/Moscow')
    return now.astimezone(zone)


# The evening report pulls the last days again (food added to yesterday
# late), the Monday summary — the whole week it sums up.
EVENING_RECHECK_DAYS = 3
WEEKLY_RECHECK_DAYS = 8


def refresh_diary(user, recheck_days=EVENING_RECHECK_DAYS):
    """Pull the food from FatSecret, the last `recheck_days` days again
    too. A failure leaves the diary as it was."""

    from fatsecret.tools import get_fooddiary_objects

    if not (user.fatsecret_token and user.fatsecret_secret):
        return
    try:
        with transaction.atomic():
            FoodDiary.objects.bulk_create(
                get_fooddiary_objects(user, recheck_days=recheck_days))
    except Exception as err:  # FatSecret down, token revoked…
        logger.warning('FatSecret refresh for %s failed: %s', user.pk,
                       type(err).__name__)
    sync_activity(user)  # calories burned, for the report's balance line


def morning_lesson(user, local, today, sent):
    """«Первые 14 дней»: today's lesson, once, after 09:00 local."""

    if ('lesson', today) in sent or not is_due(local, LESSON_AT):
        return []
    from course.bot import lesson_message
    message = lesson_message(user, today)
    return [(message, today)] if message else []


def lesson_check(user, local, today, sent):
    """The course: «Получилось?» about the action of the lesson read
    today, once, after 20:30 local."""

    from course.bot import CHECK_KIND, check_message

    if (CHECK_KIND, today) in sent or not is_due(local, LESSON_CHECK_AT):
        return []
    message = check_message(user, today)
    return [(message, today)] if message else []


def morning_workout(user, local, today, sent):
    """A training program: today's workout, once, after 08:00 local."""

    if ('workout', today) in sent or not is_due(local, WORKOUT_AT):
        return []
    from programs.bot import workout_message
    message = workout_message(user, today)
    return [(message, today)] if message else []


def access_reminder(user, local, today, sent):
    """A program's free week or subscription running out: once a day at
    most, after 12:00 local."""

    from programs.reminders import KINDS, access_message

    if (any((kind, today) in sent for kind in KINDS)
            or not is_due(local, ACCESS_AT)):
        return []
    message = access_message(user, today)
    return [(message, today)] if message else []


def photo_reminder(user, prefs, local, today, sent):
    """«Фото прогресса»: on the 1st of the month, with the reminders'
    switch, once, if the month has no photos yet."""

    if (today.day != 1 or not prefs.reminders
            or ('progress_photo', today) in sent
            or not is_due(local, PHOTO_AT)):
        return []
    from checkins.photos import reminder_message
    message = reminder_message(user, today)
    return [(message, today)] if message else []


def fact_of_the_day(user, prefs, local, today, sent):
    """«Факт»: Tuesday and Friday at 13:00, with its own switch."""

    from tgbot.facts import KIND, WEEKDAYS, fact_message

    if (not prefs.facts or local.weekday() not in WEEKDAYS
            or (KIND, today) in sent or not is_due(local, FACT_AT)):
        return []
    message = fact_message(user, today)
    return [(message, today)] if message else []


def recap_ready(user, prefs, local, today, sent):
    """«Итоги готовы»: at 15:00 the day a recap opens (or a day or two
    late), with the «Итоги недели» switch; once per recap."""

    from recap.bot import KIND, ready_message

    if (not prefs.weekly_report or (KIND, today) in sent
            or not is_due(local, RECAP_AT)):
        return []
    announced = set(NotificationLog.objects.filter(
        user=user, kind=KIND).values_list('detail', flat=True))
    message = ready_message(user, today, announced)
    return [(message, today)] if message else []


def streak_milestone(user, today, sent):
    """7, 14 or 30 days in the norm: the congratulations, before the
    evening report, once."""

    if ('streak', today) in sent:
        return []
    message = streak.streak_message(user, today)
    return [(message, today)] if message else []


def due_messages(user, prefs, now, refresh=True):
    """[(Message, log date)] due for this user right now."""

    local = local_now_for(prefs, now)
    today = local.date()
    sent = set(NotificationLog.objects.filter(
        user=user, date__gte=today - timedelta(days=1),
    ).values_list('kind', 'date'))
    from supplements.bot import due_reminders
    supplements = due_reminders(user, local, today, sent, is_due, parse_time)
    if not any(getattr(prefs, flag) for flag in NotificationSettings.FLAGS):
        return supplements
    has_project = Project.objects.filter(user=user).exists()
    fatsecret = bool(user.fatsecret_token and user.fatsecret_secret)
    due = []

    if (prefs.checkin_reminder and ('checkin', today) not in sent
            and is_due(local, parse_time(prefs.checkin_time))):
        message = digest.checkin_reminder(user, today)
        if message:
            due.append((message, today))

    evening_report = (prefs.daily_report and ('daily_report', today)
                      not in sent and is_due(local,
                                             parse_time(prefs.report_time)))
    evening_reminder = (
        prefs.reminders and has_project and fatsecret
        and not any((kind, today) in sent for kind in digest.REMINDER_KINDS)
        and is_due(local, EVENING_REMINDER_AT)
    )
    if (evening_report or evening_reminder) and refresh and has_project:
        refresh_diary(user)
    if evening_reminder:
        last_sent = dict(NotificationLog.objects.filter(
            user=user, kind__in=digest.REPEAT_AFTER_DAYS,
        ).order_by('date').values_list('kind', 'date'))
        message = digest.evening_reminder(user, today, last_sent)
        if message:
            due.append((message, today))
    if evening_report:
        due.extend(streak_milestone(user, today, sent))
        message = digest.daily_report(user, today)
        if message:
            due.append((message, today))

    due.extend(morning_workout(user, local, today, sent))
    due.extend(access_reminder(user, local, today, sent))

    due.extend(supplements)
    due.extend(morning_lesson(user, local, today, sent))
    due.extend(lesson_check(user, local, today, sent))
    due.extend(photo_reminder(user, prefs, local, today, sent))
    due.extend(fact_of_the_day(user, prefs, local, today, sent))
    due.extend(nudges(user, prefs, local, today, sent, has_project))
    due.extend(recap_ready(user, prefs, local, today, sent))

    due.extend(weekly_report(user, prefs, local, today, sent,
                             refresh and has_project))
    return morning.merge(due, user)


def nudges(user, prefs, local, today, sent, has_project):
    """Sunday's plan for the week and, gaining, one more meal — both
    «мягкие напоминания»."""

    if not prefs.reminders:
        return []
    due = []
    if (today.weekday() == 6 and ('week_plan', today) not in sent
            and is_due(local, WEEK_PLAN_AT)):
        due.append((digest.week_plan(user, today), today))
    if (has_project and ('gain_meal', today) not in sent
            and is_due(local, GAIN_MEAL_AT)):
        message = digest.gain_meal(user, today)
        if message:
            due.append((message, today))
    return due


def weekly_report(user, prefs, local, today, sent, refresh):
    """Monday's «Итоги недели», after the week is pulled again."""

    if not (prefs.weekly_report and local.weekday() == 0
            and ('weekly_report', today) not in sent
            and is_due(local, WEEKLY_AT)):
        return []
    if refresh:
        refresh_diary(user, WEEKLY_RECHECK_DAYS)
    message = digest.weekly_report(user, today)
    return [(message, today)] if message else []


def card_data(user, message):
    if message.card_date is None:
        return None
    if message.kind == 'daily_report':
        return cards.day_card(user, message.card_date)
    return cards.week_card(user, message.card_date)


def send(account, message, renderer=None):
    """The picture with a caption when it can be drawn, else the text."""

    image = None
    if renderer is not None:
        try:
            if message.share is not None:
                from share.render import render
                image = render({**message.share, 'solid': True})
            elif message.card_date is not None:
                data = card_data(account.user, message)
                image = renderer.render(data) if data else None
        except Exception:
            logger.exception('Telegram card failed for %s', account.user_id)
    if image:
        return send_photo(account.telegram_id, image, message.caption,
                          message.button, markup=message.markup)
    return send_message(account.telegram_id, message.text, message.button,
                        markup=message.markup, html=message.html)


def new_renderer():
    return CardRenderer() if settings.TELEGRAM_REPORT_CARDS else None


def set_all_notifications(telegram_id, enabled):
    """/start and /stop in the bot: every kind on or off at once."""

    # Every account of the person who wrote (a client who is a coach too).
    users = list(TelegramAccount.objects.filter(
        telegram_id=telegram_id).values_list('user_id', flat=True))
    if not users:
        return False
    for user_id in users:
        NotificationSettings.objects.update_or_create(
            user_id=user_id,
            defaults={flag: enabled for flag in NotificationSettings.FLAGS},
        )
    if not enabled:  # /stop and blocking switch the supplements off too
        from supplements.models import SupplementSettings

        SupplementSettings.objects.filter(user_id__in=users).update(
            reminders=False)
    return True


def send_checked(account, message, renderer):
    result = send(account, message, renderer)
    if result == BLOCKED:
        account.can_write = False
        TelegramAccount.objects.filter(
            telegram_id=account.telegram_id).update(can_write=False)
        set_all_notifications(account.telegram_id, False)
    return result


def deliver(account, message, log_date, renderer=None):
    """Write the log row, then send. 'skipped' if already sent."""

    try:
        with transaction.atomic():
            logs = [NotificationLog.objects.create(
                user=account.user, kind=kind, date=log_date,
                detail=message.detail if kind == message.kind else '',
            ) for kind in (message.kind, *message.also)]
    except IntegrityError:
        return 'skipped'
    result = send_checked(account, message, renderer)
    if result == FAILED:
        for log in logs:  # try again on the next run, while still in time
            log.delete()
    return result


def coach_due(coach, prefs, now):
    """The Monday summary for a coach, at 10:00 their time; the
    «Итоги недели» switch turns it off."""

    local = local_now_for(prefs, now)
    today = local.date()
    if (not prefs.weekly_report or local.weekday() != 0
            or not is_due(local, WEEKLY_AT)
            or NotificationLog.objects.filter(
                user=coach, kind='coach_week', date=today).exists()):
        return []
    message = coach_week.coach_summary(coach, today)
    return [(message, today)] if message else []


def coach_recipients():
    return User.objects.filter(
        role=User.Roles.COACH, is_active=True, telegram__can_write=True,
    ).select_related('telegram')


def recipients():
    return User.objects.filter(
        role=User.Roles.USER, is_active=True, telegram__can_write=True,
    ).select_related('telegram')


def run(now=None, dry_run=False, usernames=None, refresh=True):
    """Send everything that's due. dry_run: only return what would go."""

    if not dry_run:
        from training.calories import apply_due

        apply_due()  # «с завтра» — the plans whose new day has come
    now = now or timezone.now()
    users = recipients()
    if usernames:
        users = users.filter(username__in=usernames)
    report = []
    renderer = None if dry_run else new_renderer()
    try:
        for user in users:
            report.extend(run_for(user, now, dry_run, refresh, renderer))
        coaches = coach_recipients()
        if usernames:
            coaches = coaches.filter(username__in=usernames)
        for coach in coaches:
            report.extend(run_for(coach, now, dry_run, refresh, renderer,
                                  due=coach_due))
    finally:
        if renderer is not None:
            renderer.close()
    return report


def run_for(user, now, dry_run, refresh, renderer, due=None):
    """[(username, Message, result)] for one user."""

    prefs = (NotificationSettings.objects.filter(user=user).first()
             or NotificationSettings(user=user))
    try:
        messages = (due(user, prefs, now) if due else
                    due_messages(user, prefs, now,
                                 refresh=refresh and not dry_run))
    except Exception as err:
        logger.exception('Telegram schedule for %s failed: %s', user.pk,
                         type(err).__name__)
        return []
    report = []
    for message, log_date in messages:
        if dry_run:
            report.append((user.username, message, 'dry-run'))
            continue
        try:
            result = deliver(user.telegram, message, log_date, renderer)
        except Exception:
            # Unknown delivery state. Keep the reservation to avoid replay.
            logger.exception('Telegram delivery failed for %s', user.pk)
            result = FAILED
        report.append((user.username, message, result))
        if result == BLOCKED:
            break
        time.sleep(PAUSE_BETWEEN_SENDS)
    return report


def send_now(user, kind, now=None):
    """Send one message to the user right away, ignoring the time and the
    log — the «Прислать пример» button in the app. None if there's nothing
    to say yet (e.g. no food logged)."""

    now = now or timezone.now()
    prefs = (NotificationSettings.objects.filter(user=user).first()
             or NotificationSettings(user=user))
    today = local_now_for(prefs, now).date()
    if kind == 'daily_report':
        refresh_diary(user)
        last = FoodDiary.objects.filter(
            user=user, date__lte=today, calories_actual__gt=0,
        ).order_by('-date').first()
        message = digest.daily_report(user, last.date) if last else None
    elif kind == 'weekly_report':
        refresh_diary(user, WEEKLY_RECHECK_DAYS)
        monday = today - timedelta(days=today.weekday())
        message = digest.weekly_report(user, monday)
    elif kind == 'coach_week':
        monday = today - timedelta(days=today.weekday())
        message = coach_week.coach_summary(user, monday)
    else:
        message = digest.Message(
            kind='checkin',
            text='Доброе утро! Чек-ин за 10 секунд: сон, бодрость, стресс, '
                 'голод.',
            button=('Отметить', '/quick-add?section=checkin'),
        )
    if message is None:
        return None
    renderer = new_renderer()
    try:
        return send_checked(user.telegram, message, renderer)
    finally:
        if renderer is not None:
            renderer.close()


def as_local(naive, zone='Europe/Moscow'):
    """For the command: «2026-11-23 21:05» in a zone → aware datetime."""

    return pytz.timezone(zone).localize(
        datetime.strptime(naive, '%Y-%m-%d %H:%M'),
    )
