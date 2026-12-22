import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import guard as g


class GuardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = patch.object(g, 'ROOT', Path(tmp.name))
        root.start()
        self.addCleanup(root.stop)

    @patch('guard.notify')
    def test_levels_and_recovery(self, notify):
        for pct in (74, 75, 82, 85, 85, 95, 98, 90, 72, 72):
            g.report({'/dev/test': (500, pct)})
        self.assertEqual(notify.call_count, 5)

    @patch('guard.notify')
    def test_retry(self, notify):
        notify.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            g.report({'disk': (0, 95)})
        self.assertEqual(g.read('alerts'), {})

    def image(self, layers):
        return dict(config='sha256:' + 'a' * 64,
                    digest='sha256:' + 'b' * 64,
                    layers=[('sha256:' + c * 64, 10, 100) for c in layers])

    @patch('guard.notify')
    def test_space(self, notify):
        costs = (100, 200, 300)
        need = g.PG_RESERVE + g.SYSTEM + 600
        g.require_space({'root': (need, 65)}, costs)
        for free, pct in [(need - 1, 65), (8 * g.GIB, 95)]:
            with self.assertRaises(SystemExit):
                g.require_space({'docker': (free, pct)}, costs)
        self.assertEqual(notify.call_count, 2)

    def test_prefix(self):
        plan = dict(backend=self.image('abc'), frontend=self.image('ab'))
        self.assertEqual(g.estimate(plan, set())[:2], (30, 300))
        cached = g.chains(['sha256:' + c * 64 for c in 'ab'])
        self.assertEqual(g.estimate(plan, cached)[:2], (10, 100))
        plan['backend'] = self.image('db')
        self.assertEqual(g.estimate(plan, cached)[:2], (20, 200))

    def test_missing(self):
        for item in (self.image(''), self.image('z'), self.image('a')):
            if item == self.image('a'):
                item['layers'][0] = ('sha256:' + 'a' * 64, -1, 5)
            with self.assertRaises(ValueError):
                g.estimate(dict(backend=item, frontend=self.image('b')), set())

    @patch('guard.notify')
    def test_last_disk_reading(self, notify):
        actual = {'root': (1962946560, 81)}
        g.require_space(actual, (2 * g.MIB, 5 * g.MIB, 65 * g.MIB))
        with self.assertRaises(SystemExit):
            g.require_space(actual, (0, 883114286, 0))
        with self.assertRaises(SystemExit):
            g.require_space({'root': (g.GIB, 89)}, (0, 0, 0))

    @patch('guard.notify')
    @patch('guard.docker')
    def test_database(self, docker, notify):
        docker.side_effect = ['db\nbackend', '/dev/x 500000 100 100 50% /']
        with self.assertRaises(SystemExit):
            g.check_database()
        notify.assert_called_once()

    @patch('guard.notify')
    @patch('guard.snapshot')
    @patch('guard.measure')
    @patch('guard.check_database')
    @patch('guard.targets')
    @patch('guard.healthy')
    @patch('guard.cleanup')
    @patch('guard.subprocess.run')
    @patch('guard.docker')
    def test_release(self, docker, pull, cleanup, health, targets, db,
                     measure, snapshot, notify):
        plan = {svc: self.image('a') for svc in g.SERVICES}
        refs = {svc: svc + ':latest' for svc in g.SERVICES}
        targets.return_value = refs, (10, 100, 10)
        good = {'disk': (2 * g.GIB, 80)}
        bad = {'disk': (g.GIB, 90)}
        measure.side_effect = [bad, good, bad, good, good]
        item = plan['backend']
        info = item['config'] + ' ' + g.json.dumps([item['layers'][0][0]])
        docker.side_effect = lambda *a: '--pull' if '--help' in a else info
        with self.assertRaises(SystemExit):
            g.release(plan)
        pull.assert_not_called()
        with self.assertRaises(SystemExit):
            g.release(plan)
        snapshot.assert_not_called()
        g.release(plan)
        snapshot.assert_called_once()
        pinned = 'backend@' + item['digest']
        self.assertIn(pinned, pull.call_args_list[0][0][0])
        measure.side_effect = [good]
        info = item['digest'] + ' []'
        with self.assertRaises(ValueError):
            g.release(plan)
        measure.side_effect = [good, good]
        info = item['digest'] + ' ' + g.json.dumps([item['layers'][0][0]])
        g.release(plan)
        docker.assert_any_call('tag', item['digest'], 'backend:latest')
        snapshot.reset_mock()
        measure.side_effect = [good]
        info = 'unexpected []'
        with self.assertRaises(ValueError):
            g.release(plan)
        snapshot.assert_not_called()

    def test_cleanup_protected(self):
        images = {g.tag(s, v): s + v for s in g.SERVICES
                  for v in ('before62', 'before63')}
        images.update({'postgres:latest': 'x', 'other:before62': 'y'})
        self.assertEqual(g.removable(images, 'before63', {'backendbefore62'}),
                         [g.tag('frontend', 'before62')])
        del images[g.tag('backend', 'before63')]
        with self.assertRaises(RuntimeError):
            g.removable(images, 'before63', set())

    @patch('guard.docker')
    def test_failed_rollout(self, docker):
        g.write('pending', dict(version='r2'))
        g.cleanup()
        docker.assert_not_called()
        with self.assertRaises(RuntimeError):
            g.snapshot()

    @patch('guard.healthy')
    @patch('guard.active')
    @patch('guard.cleanup')
    def test_success(self, cleanup, active, health):
        g.write('pending', dict(version='r2', pair={'backend': 'old'}))
        active.return_value = {'backend': 'new'}
        g.confirm()
        self.assertEqual(g.read('rollback')['version'], 'r2')
        cleanup.assert_called_once()
