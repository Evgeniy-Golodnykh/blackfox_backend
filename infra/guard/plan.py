"""Measure immutable Linux/amd64 registry images on the CI runner."""
import base64
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def size(path, layer):
    compressed = path.stat().st_size
    if compressed != layer['size']:
        raise ValueError('Incomplete registry layer')
    media = layer['mediaType']
    if media.endswith('gzip'):
        reader = gzip.open
    elif media.endswith('.tar'):
        reader = open
    else:
        raise ValueError('Unsupported compression')
    total = 0
    checksum = hashlib.sha256()
    with reader(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(chunk)
            total += len(chunk)
    return ['sha256:' + checksum.hexdigest(), compressed, total]


def image(source):
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(['skopeo', '--override-os', 'linux',
                        '--override-arch', 'amd64', 'copy', '--quiet',
                        '--preserve-digests', 'docker://docker.io/' + source,
                        'dir:' + tmp], check=True, stdout=sys.stderr)
        raw = (Path(tmp) / 'manifest.json').read_bytes()
        manifest = json.loads(raw)
        layers = [size(Path(tmp) / item['digest'].split(':')[1], item)
                  for item in manifest['layers']]
        return dict(digest='sha256:' + hashlib.sha256(raw).hexdigest(),
                    config=manifest['config']['digest'], layers=layers)


if __name__ == '__main__':
    data = dict(backend=image(sys.argv[1]), frontend=image(
        Path('infra/web-release.txt').read_text().split('image ')[1].strip()))
    print(base64.b64encode(json.dumps(data).encode()).decode())
