"""«Подсказка к еде»: when a meal comes in from FatSecret, one line under
the day's rings — what is still short today and plain food that closes
it. By BFN's rules, no AI: instant and free. Meal names only (breakfast,
lunch…), never the client's dishes."""

from django.core.cache import cache

from training.goals import GAIN, LOSE

# Plain food a coach would suggest: (name, meal, kcal, protein, fibre).
FOODS = (
    ('Курица 150 г + овощи', 'ужин', 250, 45, 5),
    ('Творог 5 % 200 г', 'перекус', 240, 34, 0),
    ('Рыба 150 г + салат', 'ужин', 230, 33, 4),
    ('Греческий йогурт 200 г', 'перекус', 130, 20, 0),
    ('3 яйца', 'ужин', 230, 19, 0),
    ('Тунец в с/с, банка', 'перекус', 110, 24, 0),
    ('Протеиновый коктейль', 'перекус', 120, 24, 1),
    ('Фасоль 200 г', 'гарнир', 200, 14, 12),
)
FIBRE = (
    ('Овощи 300 г к ужину', 'ужин', 90, 4, 9),
    ('Ягоды 150 г', 'перекус', 70, 1, 7),
    ('Отруби 30 г в йогурт', 'перекус', 60, 4, 8),
    ('Груша или яблоко', 'перекус', 90, 0, 5),
)
EXTRA = (  # gaining: calories without heavy volume
    ('Молоко 500 мл + банан', 'перекус', 350, 17, 3),
    ('Орехи 40 г', 'перекус', 250, 7, 3),
    ('Овсянка на молоке', 'перекус', 380, 15, 6),
    ('Арахисовая паста 2 ст. л. + хлеб', 'перекус', 330, 12, 4),
)
LIGHT_SWEET = (
    ('Ягоды 150 г', 'вечер', 70, 1, 7),
    ('Йогурт без сахара', 'вечер', 100, 10, 0),
    ('Чай с корицей', 'вечер', 5, 0, 0),
)

PROTEIN_GAP = 15     # g still to eat for a protein hint
FIBRE_GAP = 8
GAIN_GAP = 300       # kcal still to eat on the gain goal
SUGAR_NEAR = 0.8     # share of the sugar norm


def num(value):
    return f'{round(value):,}'.replace(',', ' ')


def meals_today(user, day, eaten):
    """Calories by meal from FatSecret, cached while the day's total holds
    (a new meal changes it)."""

    from tgbot.cards import meals_for

    key = f'food-hint:{user.pk}:{day.isoformat()}:{eaten}'
    meals = cache.get(key)
    if meals is None:
        meals = meals_for(user, day)
        cache.set(key, meals, 60 * 30)
    return meals


def pick(foods, room, field, count=3):
    """Up to `count` foods that fit `room` kcal (None: any), best first."""

    index = {'protein': 3, 'fibre': 4, 'kcal': 2}[field]
    fitting = [f for f in foods if room is None or f[2] <= room]
    fitting.sort(key=lambda f: -f[index])
    return [{'name': f[0], 'meal': f[1], 'kcal': f[2],
             'gain': f'+{f[index]} {"ккал" if field == "kcal" else "г"}'}
            for f in fitting[:count]]


def _calories_left(diary, eaten):
    target = diary.calories_target or 0
    return target - eaten if target > 0 else None


def _calorie_summary(eaten, calories_left):
    if calories_left is None:
        return f'За день {num(eaten)} ккал'
    if calories_left > 0:
        return f'осталось {num(calories_left)} ккал'
    return 'калории уже набраны'


def hint_for(user, day):
    """{signature, meals, hint, options} for the day, or None while the
    diary is empty. `hint` None: nothing worth saying."""

    from training.goals import goal_of
    from training.models import FoodDiary, Project

    diary = FoodDiary.objects.filter(user=user, date=day,
                                     calories_actual__gt=0).first()
    if diary is None:
        return None
    goal = goal_of(Project.objects.filter(user=user).first())
    eaten = round(diary.calories_actual or 0)
    meals = meals_today(user, day, eaten)
    last = meals[-1]['name'] if meals else None
    lead = f'{last} учтён' if last else 'Еда учтена'
    calories_left = _calories_left(diary, eaten)
    protein = round(diary.protein_actual or 0)
    protein_left = (diary.protein_target or 0) - protein
    fibre_left = (diary.fiber_target or 0) - round(diary.fiber_actual or 0)
    sugar = round(diary.sugar_actual or 0)
    room = (None if goal == GAIN or calories_left is None
            else max(calories_left, 0))
    hint, options = None, []

    if (goal == GAIN and calories_left is not None
            and calories_left >= GAIN_GAP):
        options = pick(EXTRA, None, 'kcal')
        hint = {'kind': 'calories',
                'title': f'{lead} — {num(eaten)} из '
                         f'{num(diary.calories_target)} ккал',
                'text': f'До нормы {num(calories_left)} ккал. На наборе '
                        f'главное — добрать: {options[0]["name"].lower()} '
                        f'даст {options[0]["gain"]}.',
                'sheet': f'Добрать {num(calories_left)} ккал'}
    elif protein_left >= PROTEIN_GAP and (room is None or room >= 100):
        options = pick(FOODS, room, 'protein')
        if options:
            two = ' или '.join(o['name'].lower() for o in options[:2])
            hint = {'kind': 'protein',
                    'title': f'{lead} — белок {protein} из '
                             f'{num(diary.protein_target)} г',
                    'text': f'До нормы {num(protein_left)} г: {two} '
                            f'закроет почти всё.',
                    'sheet': f'Добрать {num(protein_left)} г белка'}
    if hint is None and diary.sugar_target and (
            sugar >= diary.sugar_target * SUGAR_NEAR):
        options = pick(LIGHT_SWEET, room, 'kcal')
        hint = {'kind': 'sugar',
                'title': f'{lead} — сахар {sugar} из '
                         f'{num(diary.sugar_target)} г',
                'text': 'Сладкое на сегодня почти набрано — на вечер лучше '
                        'ягоды или йогурт без сахара.',
                'sheet': 'Сладкое на вечер'}
    if hint is None and fibre_left >= FIBRE_GAP:
        options = pick(FIBRE, room, 'fibre')
        if options:
            hint = {'kind': 'fibre',
                    'title': f'{lead} — клетчатка '
                             f'{round(diary.fiber_actual or 0)} из '
                             f'{num(diary.fiber_target)} г',
                    'text': f'До нормы {num(fibre_left)} г: '
                            f'{options[0]["name"].lower()} — уже '
                            f'{options[0]["gain"]}.',
                    'sheet': f'Добрать {num(fibre_left)} г клетчатки'}
    if (hint is None and goal == LOSE and calories_left is not None
            and calories_left < 0):
        options = []
        hint = {'kind': 'over',
                'title': f'{lead} — {num(eaten)} из '
                         f'{num(diary.calories_target)} ккал',
                'text': f'Уже +{num(-calories_left)} ккал — без упрёка: '
                        f'вечером что-то лёгкое, завтра как обычно.',
                'sheet': None}
    if hint:
        hint['sub'] = _calorie_summary(eaten, calories_left)
    return {'signature': f'{eaten}:{len(meals)}', 'meals': meals,
            'hint': hint, 'options': options}
