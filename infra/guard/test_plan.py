import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import plan


class PlanTest(unittest.TestCase):
    @patch('plan.subprocess.run')
    def test_registry(self, run):
        data = b'layer' * 2000
        blob = gzip.compress(data)
        manifest = {'config': {'digest': 'sha256:' + 'a' * 64},
                    'layers': [{'digest': 'sha256:abc',
                                'mediaType': 'application/vnd.oci.tar+gzip',
                                'size': len(blob)}]}
        raw = json.dumps(manifest).encode()

        def copy(cmd, **kwargs):
            path = Path(cmd[-1][4:])
            (path / 'manifest.json').write_bytes(raw)
            (path / 'abc').write_bytes(blob)

        run.side_effect = copy
        result = plan.image('test')
        expected = 'sha256:' + hashlib.sha256(raw).hexdigest()
        self.assertEqual(result['digest'], expected)
        self.assertEqual(result['layers'][0][1:], [len(blob), len(data)])

    def test_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'blob'
            file.write_bytes(b'abc')
            with self.assertRaises(ValueError):
                plan.size(file, {'size': 4})
            with self.assertRaises(ValueError):
                plan.size(file, {'size': 3, 'mediaType': 'unknown'})
