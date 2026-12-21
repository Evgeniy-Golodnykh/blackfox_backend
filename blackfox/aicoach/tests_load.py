import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from aicoach.assist import review_input


class LoadTests(TestCase):
    @patch(
        'aicoach.assist.timeline',
        return_value={'days': [], 'combined': False},
    )
    @patch('aicoach.assist.days_before')
    def test_history(self, read, history):
        read.return_value = (
            [
                SimpleNamespace(
                    day=30,
                    title='Бег',
                    base='5 км',
                    pk=2,
                    minutes=35,
                    effort=5,
                )
            ],
            {},
        )
        data = json.loads(
            review_input(
                True, 29, [{'day': 29, 'base': 'Бег 6 км https://video'}]
            )
        )
        read.assert_called_once_with(True, 36, 7)
        self.assertIsNone(data['existing'][0]['done'])
        self.assertNotIn('https', data['proposed'][0]['plan'])
        with self.assertRaises(ValueError):
            review_input(True, 30, [{'day': 30, 'base': 'Бег'}])

    def test_invalid(self):
        for days in (
            [],
            None,
            [{'day': 30, 'base': 'x'}],
            [{'day': 1, 'base': 'x'}] * 2,
        ):
            with self.assertRaises(ValueError):
                review_input(None, 1, days)

    @patch('aicoach.assist.used_today', return_value=0)
    @patch('aicoach.coach.complete')
    def test_full_review_retry(self, complete, used):
        from aicoach.assist import ask
        from aicoach.providers import IncompleteResponseError
        text = 'я' * 19995 + 'ФИНИШ'
        content = review_input(None, 1, [{'day': 1, 'base': text}])
        ok = json.dumps(
            {'points': [{'title': 'Объём', 'text': 'Проверено'}]}
        )
        for failure in (
            IncompleteResponseError(),
            '{"points":[',
            '{"points":[null]}',
        ):
            complete.reset_mock()
            complete.side_effect = [failure, ok]
            self.assertEqual(
                ask(None, None, 1, '', content, 'load')['points'][0][
                    'title'
                ],
                'Объём',
            )
            self.assertEqual(complete.call_count, 2)
            for call in complete.call_args_list:
                self.assertEqual(
                    json.loads(call.args[3][0]['content'])['proposed'][0][
                        'plan'
                    ],
                    text,
                )
        used.side_effect = [0, 60]
        complete.reset_mock()
        complete.side_effect = [IncompleteResponseError()]
        self.assertIsNone(ask(None, None, 1, '', content, 'load'))
        self.assertEqual(complete.call_count, 1)
