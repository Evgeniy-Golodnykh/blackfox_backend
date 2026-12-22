import unittest
from unittest.mock import patch

import guard as g


def row(*tags, service=None, digests=(), parent=''):
    return dict(tags=tags, service=service, digests=digests,
                parent=parent, size=100)


class ImageTest(unittest.TestCase):
    def setUp(self):
        self.rows = {
            'a': row('app:latest', parent='g'), 'b': row('web:latest'),
            'c': row('postgres:13'), 'd': row('nginx:1'),
            'e': row(g.tag('backend', 'before63')),
            'f': row(g.tag('frontend', 'before63')),
            'g': row(service='backend'),
            'h': row(digests=['evgenferrum/blackfox@sha256:' + 'a' * 64]),
        }
        self.used = 'a b c d'
        self.deleted = []
        for name, options in [
                ('read', dict(return_value={})),
                ('active', dict(return_value=dict(backend='a', frontend='b'))),
                ('details', dict(side_effect=self.rows.get)),
                ('docker', dict(side_effect=self.command))]:
            mock = patch.object(g, name, **options)
            mock.start()
            self.addCleanup(mock.stop)

    def command(self, *args):
        if args[:2] == ('ps', '-aq'):
            return 'containers'
        if args[0] == 'system':
            return ''
        if args[0] == 'inspect':
            return self.used
        if args[:2] == ('image', 'ls'):
            self.assertIn('-aq', args)
            return ' '.join(self.rows)
        if args[:3] == ('image', 'rm', '--no-prune'):
            self.deleted.append(args[3])
            return ''
        raise AssertionError(args)

    def test_eight(self):
        g.cleanup(audit=True)
        self.assertEqual(self.deleted, [])
        g.cleanup()
        self.assertEqual(self.deleted, ['h'])

    def test_stopped_container(self):
        self.used += ' h'
        g.cleanup()
        self.assertEqual(self.deleted, [])

    def test_unrelated(self):
        for image in (row(), row('app:future', service='backend'),
                      row(digests=['stranger/app@sha256:abc']),
                      row('postgres:17')):
            self.rows['h'] = image
            g.cleanup()
        self.assertEqual(self.deleted, [])

    def test_containerd_digest(self):
        ref = 'evgenferrum/blackfox@sha256:' + 'b' * 64
        self.assertTrue(g.orphan(row(ref, digests=[ref])))
        self.assertFalse(g.orphan(row(ref, 'evgenferrum/blackfox:latest')))
        self.assertFalse(g.orphan(row(ref, 'bfn-restore-backend:r1')))
        self.assertFalse(g.orphan(row(ref, 'other/app@sha256:' + 'c' * 64)))
        self.assertFalse(g.orphan(row('evgenferrum/blackfox@sha256:bad')))

    def test_label(self):
        self.rows['h'] = row(service='frontend')
        g.cleanup()
        self.assertEqual(self.deleted, ['h'])

    def test_late_tag(self):
        sequence = list(self.rows.values()) + [row('new:latest')]
        with patch.object(g, 'details', side_effect=sequence):
            g.cleanup()
        self.assertEqual(self.deleted, [])

    def test_incomplete(self):
        del self.rows['f']
        with self.assertRaises(RuntimeError):
            g.cleanup()
        self.assertEqual(self.deleted, [])


class InspectTest(unittest.TestCase):
    @patch('guard.docker')
    def test_absent_labels(self, docker):
        key = 'sha256:' + 'a' * 64
        docker.return_value = g.json.dumps([key, None, None, None, 12, None])
        self.assertFalse(g.orphan(g.details(key)))
        self.assertNotIn('.Config.Labels', docker.call_args[0][3])
