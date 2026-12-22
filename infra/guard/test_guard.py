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

    @patch('guard.notify')
    def test_space(self, notify):
        for n in (2, 4):
            g.require_space({'root': (n * g.GIB, 65)}, n)
            for free, pct in [(n * g.GIB - 1, 65), (8 * g.GIB, 95)]:
                with self.assertRaises(SystemExit):
                    g.require_space({'docker': (free, pct)}, n)
        self.assertEqual(notify.call_count, 4)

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
