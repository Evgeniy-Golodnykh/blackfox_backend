import datetime as dt
import logging
import os
from contextlib import closing

from rauth import OAuth1Service

from course.progress import local_today
from training.models import FoodDiary, Project

logger = logging.getLogger(__name__)

CONSUMER_KEY = os.getenv('FATSECRET_CONSUMER_KEY')
CONSUMER_SECRET = os.getenv('FATSECRET_CONSUMER_SECRET')
REQUEST_TOKEN_URL = 'https://authentication.fatsecret.com/oauth/request_token'
ACCESS_TOKEN_URL = 'https://authentication.fatsecret.com/oauth/access_token'
AUTHORIZE_URL = 'https://authentication.fatsecret.com/oauth/authorize'
BASE_URL = 'https://platform.fatsecret.com/rest/server.api'
CALLBACK_URL = os.getenv('FATSECRET_CALLBACK_URL')
PARAMS_FOOD_DAILY = {'method': 'food_entries.get.v2', 'format': 'json'}
PARAMS_FOOD_MONTHLY = {'method': 'food_entries.get_month.v2', 'format': 'json'}
PARAMS_WEIGHT = {'method': 'weights.get_month.v2', 'format': 'json'}
FOOD_FIELDS = ['calories', 'carbohydrate', 'fat', 'fiber', 'protein', 'sugar']


fatsecret = OAuth1Service(
    consumer_key=CONSUMER_KEY,
    consumer_secret=CONSUMER_SECRET,
    request_token_url=REQUEST_TOKEN_URL,
    access_token_url=ACCESS_TOKEN_URL,
    authorize_url=AUTHORIZE_URL,
    base_url=BASE_URL,
)


def unix_date_converter(date):
    """A function to convert date to/from FatSceret format."""

    epoch = dt.date.fromtimestamp(0)
    if type(date) is str:
        return (dt.date.fromisoformat(date) - epoch).days
    if type(date) is int:
        return epoch + dt.timedelta(date)
    return (date - epoch).days


def daily_food_caclulator(foods, weight, project, date, user=None):
    """A function for calculating and compiling a daily food diary."""

    instance = {'user': user, 'date': date} if not project else {
        'user': project.user,
        'date': date,
        'calories_target': project.target_calories,
        'carbohydrate_target': project.target_carbohydrate,
        'fat_target': project.target_fat,
        'fiber_target': project.target_fiber,
        'protein_target': project.target_protein,
        'sugar_target': project.target_sugar,
        'weight_actual': weight if weight else 0,
        'weight_target': project.target_weight,
    }
    for food in foods:
        for field in FOOD_FIELDS:
            key = f'{field}_actual'
            instance[key] = round(
                instance.get(key, 0) + float(food.get(field, 0)), 2
            )
    return instance


def unique_food_nutrients_caclulator(daily_foods, sum_foods):
    """A function for calculating nutrients of unique food."""

    for food in daily_foods:
        food_entry_name = food.get('food_entry_name')
        totals = sum_foods.setdefault(food_entry_name, {})
        for key in FOOD_FIELDS:
            totals[key] = round(totals.get(key, 0)
                                + float(food.get(key) or 0), 2)
    return sum_foods


def listed_entries(data):
    """FatSecret sends a day's lone dish bare: always a list here."""

    day = data.get('food_entries')
    if isinstance(day, dict) and isinstance(day.get('food_entry'), dict):
        day['food_entry'] = [day['food_entry']]
    return data


def valid_food_day(data):
    # A missing payload or an error is not proof of an empty diary.
    if not isinstance(data, dict) or data.get('error'):
        return False
    if 'food_entries' not in data:
        return False
    day = data['food_entries']
    if day is None:
        return True
    if not isinstance(day, dict):
        return False
    items = day.get('food_entry', [])
    if isinstance(items, dict):
        items = [items]
    return isinstance(items, list) and all(
        isinstance(e, dict) and 'calories' in e for e in items)


def get_fatsecret_data(session, params, date):
    """A function for obtaining FatSecret user data."""

    params = {**params, 'date': unix_date_converter(date)}
    response = session.get(BASE_URL, params=params, timeout=6)
    if getattr(response, 'ok', True) is False:
        raise KeyError('FatSecret HTTP error')
    fatsecret_data = response.json()
    if fatsecret_data.get('error'):
        message = fatsecret_data.get('error').get('message')
        raise KeyError(message)
    if params['method'] == PARAMS_FOOD_DAILY['method']:
        if not valid_food_day(fatsecret_data):
            raise KeyError('Invalid day')
        return listed_entries(fatsecret_data).get('food_entries')
    monthly_weights = (fatsecret_data['month'] or {}).get('day')
    if isinstance(monthly_weights, dict):
        monthly_weights = [monthly_weights]
    return dict() if not monthly_weights else {
        unix_date_converter(int(daily_weight['date_int'])):
        float(daily_weight['weight_kg'])
        for daily_weight in monthly_weights
    }


def stored_entries(user, date):
    from meals.models import FoodEntry
    from meals.services import as_fatsecret

    entries = FoodEntry.objects.filter(user=user, date=date)
    return [{**as_fatsecret(e), 'only_bfn': not e.fatsecret_entry_id}
            for e in entries]


def read_day(user, date, session=None, reconcile=False):
    """Return the app's complete list and a partial-data flag."""

    from meals.services import (
        day_entries, fatsecret_session, linked, match_fatsecret,
        refresh,
    )

    if not linked(user):
        return day_entries(user, date, []), False
    try:
        if session is None:
            with closing(fatsecret_session(user)) as connection:
                day = get_fatsecret_data(connection, PARAMS_FOOD_DAILY, date)
        else:
            day = get_fatsecret_data(session, PARAMS_FOOD_DAILY, date)
    except Exception as error:  # noqa: B902
        logger.warning('Diary unavailable: %s', type(error).__name__)
        return stored_entries(user, date), True
    listed = (day or {}).get('food_entry') or []
    if reconcile:
        from meals.diary_catalog import remember
        remember(user, listed)
    if reconcile and match_fatsecret(user, date, listed):
        refresh(user, date)
    return day_entries(user, date, listed), False


def get_fooddiary_objects(user, reload=False, recheck_days=0):
    """A function to create FoodDiary instance from FatSecret data.

    By default only the latest stored day and the ones after it are pulled
    again. `recheck_days` pulls the last N days again too: food added in
    FatSecret to a day already stored (late, or not synced on the phone
    yet) is picked up only so. Call it inside a transaction: the days are
    replaced together with the new totals."""

    from training.calories import apply_due

    apply_due(user)
    fooddiary = FoodDiary.objects.filter(user=user).first()
    project = Project.objects.filter(user=user).first()
    today = local_today(user)
    lookback_date = today - dt.timedelta(90)
    start = max(project.start_date, lookback_date) if project else today
    if reload or not fooddiary:
        last_diary_date = start
    elif recheck_days:
        last_diary_date = max(
            min(fooddiary.date, today - dt.timedelta(recheck_days - 1)),
            start if project else lookback_date)
    else:
        last_diary_date = max(fooddiary.date, lookback_date)
    # Never discard days outside the interval we can actually re-fetch.
    first_date = last_diary_date
    from meals.diary import lock_diary

    with closing(fatsecret.get_session(
            token=(user.fatsecret_token, user.fatsecret_secret))) as session:
        days = fetch_days(session, first_date, today)
    # Serialize only the local merge with edits, never the network calls.
    lock_diary(user)
    FoodDiary.objects.filter(
        user=user, date__range=(first_date, today)).delete()
    return collect_days(user, project, days, reload)


def fetch_days(session, date, today):
    days = []
    month = None
    while date <= today:
        if date.month != month:
            weights = get_fatsecret_data(session, PARAMS_WEIGHT, date)
            month = date.month
        daily = get_fatsecret_data(session, PARAMS_FOOD_DAILY, date)
        days.append((date, weights.get(date), (daily or {}).get('food_entry')
                     or []))
        date += dt.timedelta(days=1)
    return days


def collect_days(user, project, days, reload):
    from meals.diary_catalog import remember
    from meals.services import as_fatsecret, extras, match_fatsecret
    from training.calories import targets_on

    changes = [] if reload or project is None else list(
        project.changes.filter(status='applied'))
    result = []
    remember(user, (food for _, _, items in days for food in items))
    for date, weight, listed in days:
        match_fatsecret(user, date, listed)
        foods = listed + [as_fatsecret(e) for e in extras(user, date)]
        if foods:
            totals = daily_food_caclulator(foods, weight, project, date, user)
            totals.update(targets_on(changes, date))
            result.append(FoodDiary(**totals))
    return result


def get_weekly_food_nutrients(user):
    """Seven local calendar days including today, grouped by food."""

    from meals.services import fatsecret_session, linked

    today = local_today(user)
    totals = {}
    partial = False
    try:
        session = fatsecret_session(user) if linked(user) else None
    except Exception:  # noqa: B902
        partial, session = True, None
    try:
        for offset in range(7):
            date = today - dt.timedelta(days=offset)
            if partial:
                entries = stored_entries(user, date)
            else:
                entries, partial = read_day(user, date, session)
            unique_food_nutrients_caclulator(entries, totals)
    finally:
        if session is not None:
            session.close()
    return totals, partial


def merged_month(user, date, data):
    from meals.models import FoodEntry
    from meals.services import as_fatsecret, linked

    if not isinstance(data, dict):
        data = {}
    partial = linked(user) and ('month' not in data or bool(data.get('error')))
    month = {} if partial else data.get('month') or {}
    days = month.get('day') or []
    if isinstance(days, dict):
        days = [days]
    by_day = {int(day['date_int']): day for day in days}
    entries = FoodEntry.objects.filter(user=user, date__year=date.year,
                                       date__month=date.month)
    if linked(user) and not partial:
        entries = entries.filter(fatsecret_entry_id='').exclude(
            base=FoodEntry.Base.FATSECRET)
    for entry in entries:
        key = unix_date_converter(entry.date)
        day = by_day.setdefault(key, {'date_int': str(key)})
        food = as_fatsecret(entry)
        for field in FOOD_FIELDS[:4]:
            day[field] = str(round(float(day.get(field) or 0)
                                   + float(food[field]), 2))
    month['day'] = [by_day[key] for key in sorted(by_day)]
    return {'month': month, 'partial': partial}
