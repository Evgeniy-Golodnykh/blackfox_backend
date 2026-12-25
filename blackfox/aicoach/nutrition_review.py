"""Two non-overlapping windows ending yesterday, in the client's timezone."""
import re
from datetime import timedelta
from statistics import mean

from training.models import FoodDiary

ASK = re.compile(
    r'^(?:разбери|проанализируй|оцени) (?:мо[её] )?(?:питание|рацион)'
    r'(?: за (?:последнюю неделю|неделю|7 дней))?[.!?]*$', re.I)

GUIDE = """Сравни последние 7 завершённых дней с предыдущими 7.
Для этих периодов используй сводку ниже, не смешивай с календарными
неделями. Сегодня ещё идёт. Пропуск записи не означает голодание.
Если в периоде меньше 4 записей, не обобщай его на неделю.
Скажи, что получается, и выдели одну повторяющуюся трудность по фактам.
Отклонение от плана не равно дефициту энергии. Для баланса нужны данные
расхода, для тренда веса используй только «Динамику». Не объясняй
изменение веса одним продуктом или днём. Без цели не оценивай соблюдение.
Оцени белок и клетчатку по доступным значениям. Общий сахар не равен
добавленному. Не выдумывай блюда. Предложи одно конкретное действие
на неделю с учётом привычек и рекомендаций тренера, без изменения норм.
Если данных нет, коротко предложи начать с записи обычного дня.
"""


def metric(rows, key, label):
    pairs = [(getattr(d, key + '_actual'), getattr(d, key + '_target'))
             for d in rows if getattr(d, key + '_actual') is not None]
    if not pairs:
        return ''
    line = (f'{label}: среднее {mean(v for v, _ in pairs):.0f} '
            f'за {len(pairs)} д.')
    planned = [(v, t) for v, t in pairs if t and t > 0]
    if not planned:
        return line + ' Нет цели.'
    if key == 'calories':
        hits = sum(abs(v - t) * 10 <= t for v, t in planned)
        delta = mean(v - t for v, t in planned)
        return (f'{line} В плане ±10%: {hits}/{len(planned)}, '
                f'в среднем к плану {delta:+.0f} ккал.')
    hits = sum(v >= t for v, t in planned)
    return f'{line} Достигнута цель: {hits}/{len(planned)}.'


def prompt(user, today, brief):
    if brief['careful'] or not brief['diary']:
        return ''
    rows = list(FoodDiary.objects.filter(
        user=user, date__gte=today - timedelta(days=14),
        date__lt=today, calories_actual__gt=0))
    lines = [GUIDE]
    for offset in (7, 14):
        start = today - timedelta(days=offset)
        end = start + timedelta(days=6)
        days = [d for d in rows if start <= d.date <= end]
        lines.append(f'{start} — {end}: записей {len(days)}/7.')
        for key, label in [('calories', 'Ккал'), ('protein', 'Белок, г'),
                           ('fiber', 'Клетчатка, г')]:
            line = metric(days, key, label)
            if line:
                lines.append(line)
    return '\n'.join(lines)
