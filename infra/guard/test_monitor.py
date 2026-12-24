from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import guard
import monitor


class MonitorTest(unittest.TestCase):
    @patch('monitor.time.time', return_value=1000)
    @patch('guard.docker')
    def test_log_sources(self, docker, clock):
        for kind, command in (('file', 'exec'), ('', 'logs')):
            docker.side_effect = [kind, 'BFN 992.123 api 504 0 rt=6']
            self.assertEqual(monitor.log_counts(), {'504': 1})
            self.assertEqual(docker.call_args[0][1], command)

    def test_window(self):
        lines = ['BFN 701.100 api 503 9 rt=1.0',
                 'BFN 699.999 api 502 9 rt=0.1',
                 'BFN 992.123 js 200 503 rt=0.4',
                 'BFN 998.123 page 504 0 rt=14', 'old log 502']
        self.assertEqual(monitor.recent(lines, 1000),
                         {'503': 1, '200': 1, '504': 1})

    def test_threshold(self):
        state = {}
        evaluate = monitor.evaluate
        self.assertFalse(evaluate(state, Counter({'502': 2}), True, False))
        self.assertTrue(evaluate(state, Counter({'200': 1}), True, False))
        self.assertFalse(evaluate(state, Counter({'200': 1}), False, False))
        for code in monitor.CODES:
            msg = evaluate(state, Counter({code: 3}), False, False)
            self.assertIn(code + ' — 3', msg[0])

    def test_check_api(self):
        with patch.object(monitor, 'get', return_value=b'[]'):
            self.assertFalse(monitor.failed(monitor.api))
        with patch.object(monitor, 'get', return_value=b'<html>'):
            self.assertTrue(monitor.failed(monitor.api))

    def test_bundle(self):
        html = b'<script src="/_expo/static/js/web/__common-aaa.js">'
        with patch.object(monitor, 'get', side_effect=[html, b'broken']):
            self.assertFalse(monitor.site(True))
        with patch.object(monitor, 'get', side_effect=[html, b'x' * 2000]):
            self.assertTrue(monitor.site(True))

    @patch('monitor.log_counts')
    @patch('monitor.api', return_value=True)
    @patch('monitor.site', return_value=True)
    @patch('guard.urlopen')
    def test_delivery(self, send, site, api, logs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = patch.object(guard, 'ROOT', Path(tmp.name))
        root.start()
        self.addCleanup(root.stop)
        env = ('TELEGRAM_BOT_TOKEN=test-token\n'
               'TELEGRAM_NOTIFY_CHAT_ID=test-chat')
        orig = Path.read_text

        def read(path):
            return env if path == Path('.env') else orig(path)

        resp = send.return_value.__enter__.return_value
        resp.read.side_effect = [json.dumps({'ok': ok})
                                 for ok in [False, True, True]]
        logs.return_value = Counter({'502': 1, '503': 1, '504': 1})
        with patch.object(Path, 'read_text', read):
            with self.assertRaises(SystemExit):
                monitor.watch()
            self.assertFalse(guard.read('availability').get('alerted'))
            monitor.watch()
            monitor.watch()
            self.assertEqual(send.call_count, 2)
            logs.return_value = Counter({'200': 30})
            monitor.watch()
            self.assertEqual(send.call_count, 2)
            monitor.watch()
            monitor.watch()
        self.assertEqual(send.call_count, 3)
        for i, call in enumerate(send.call_args_list):
            request = call[0][0]
            self.assertEqual(request.full_url,
                             'https://api.telegram.org/bottest-token/'
                             'sendMessage')
            data = parse_qs(request.data.decode())
            self.assertEqual(data['chat_id'], ['test-chat'])
            text = data['text'][0]
            self.assertIn('восстановлена' if i == 2 else '502 — 1', text)
