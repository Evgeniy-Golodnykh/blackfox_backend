from django.test import SimpleTestCase

from .timed_program import recover

SOURCE = """1. 4х каждые 3.00 мин,
8-6-6-4 становых тяг,
Все подходы рабочие, комфортно-тяжелые, можно тянуть разнохватом,\
 можно тянуть тяжело, сегодня все можно;
2. Таймер на 15 минут:
00-08,
AMRAP 8:
-6 рывков с пола в стойку,
6 метров выпады со штангой над головой,
12 приседаний со штангой на спине,
08-10,
Отдых,
10-15,
5х:
-10 отрезков фермера с гантелями, отрезок 7.5 метров,
2-4-6-8-10 (по раундам) фронтальных бурпи через короб,
Штанга на первой части 60 кг
З. Ассаулт, 15 минут,
ПЕРВЫЕ 5 МИНУТ 40 секунд крутим, 20 секунд отдыхаем,
ВТОРЫЕ 5 МИНУТ 30 секунд крутим, 30 секунд отдыхаем,
ПОСЛЕДНИЕ 5 МИНУТ 20 секунд крутим, 40 секунд отдыхаем"""


class TimedTests(SimpleTestCase):
    def test_merged(self):
        out = recover(SOURCE, '## Один комплекс', False)
        self.assertEqual(out.count('## '), 3)
        for part in ['3:00', '8-6-6-4', 'AMRAP 8', '08:00–10:00',
                     '60 кг', '7.5 метров', '2-4-6-8-10', '20 секунд крутим']:
            self.assertIn(part, out)

    def test_days(self):
        for raw in [SOURCE + '\nДень 2\nБег', '1. Жим\n2. Присед']:
            self.assertEqual(recover(raw, 'ok', False), 'ok')
        dated = '23.12.2026 · Зал\n' + SOURCE
        formatted = recover(dated, '', True)
        self.assertTrue(formatted.startswith('# 23.12.2026 · Зал'))

    def test_loss(self):
        src = '1. EMOM 5\n10 отжиманий\n2. Бег\n20 минут'
        good = (
            '# День 1 · Тренировка\n## EMOM 5\n'
            '• 10 отжиманий\n## Бег\n• 20 минут'
        )
        self.assertEqual(recover(src, good, False), good)
        for wrong in ['15 отжиманий', '10 приседаний']:
            bad = good.replace('10 отжиманий', wrong)
            self.assertIn('10 отжиманий', recover(src, bad, False))

    def test_timer_order(self):
        raw = '1. EMOM 5\n10 кг\n2. Бег\n40 секунд работа 20 секунд отдых'
        out = recover(raw, '', False)
        swapped = out.replace('40 секунд работа 20', '20 секунд работа 40')
        for bad in [out.replace('кг', 'м'), swapped]:
            self.assertEqual(recover(raw, bad, False), out)

    def test_calendar_anchor(self):
        raw = 'Опорная дата: 24.12.2026\n' + SOURCE
        text = recover(raw, '## Комплекс', True)
        self.assertTrue(text.startswith('# 24.12.2026\n'))
        self.assertEqual(text.count('## '), 3)
