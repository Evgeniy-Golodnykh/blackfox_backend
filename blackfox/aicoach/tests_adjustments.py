import json
from unittest import TestCase

from aicoach.adjustments import changes, context


class AdjustmentTest(TestCase):
    def test_constraints(self):
        data = dict(start_day=29, existing=[
            dict(day=22, done=True, date='2026-12-14'),
            dict(day=23, done=None, date='2026-12-15')],
            proposed=[dict(day=29, plan='Присед 4×6–8\nhttps://x/4x8')])
        text = context(data)
        options = json.loads(text)['options']
        self.assertEqual(len(options), 2)
        item = dict(id=options[0]['id'], value='3', evidence=1, reason='RPE 9')
        self.assertEqual(changes(text, [
            dict(item, id='missing'), dict(item, value='0'),
            dict(item, evidence=2), dict(item, evidence=True)]), [])
        result = changes(text, [item, item])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['after'], 'Присед 3×6–8')
        data['existing'] = []
        self.assertEqual(changes(context(data), [item]), [])
