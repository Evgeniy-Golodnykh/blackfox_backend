"""BFN host guard. Run from the Compose project directory, outside Docker."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path.home() / '.bfn-guard'
GIB = 1024 ** 3
SERVICES = ('backend', 'frontend')
LEVELS = (75, 85, 95)
MANAGED = re.compile(r'bfn-restore-(backend|frontend):(before[0-9]+|r[0-9]+)')


def run(*args):
    return subprocess.check_output(args, text=True, timeout=45).strip()


def docker(*args):
    return run('sudo', '-n', 'docker', *args)


def read(name):
    path = ROOT / name
    return json.loads(path.read_text()) if path.exists() else {}


def write(name, data):
    tmp = ROOT / (name + '.tmp')
    tmp.write_text(json.dumps(data))
    tmp.replace(ROOT / name)


def notify(message):
    env = {}
    for line in Path('.env').read_text().splitlines():
        key, _, value = line.partition('=')
        if key in ('TELEGRAM_BOT_TOKEN', 'TELEGRAM_NOTIFY_CHAT_ID'):
            env[key] = value.strip().strip('"').strip("'")
    url = 'https://api.telegram.org/bot' + env['TELEGRAM_BOT_TOKEN']
    data = urlencode(dict(chat_id=env['TELEGRAM_NOTIFY_CHAT_ID'],
                          text=message)).encode()
    with urlopen(Request(url + '/sendMessage', data), timeout=10) as resp:
        if not json.load(resp).get('ok'):
            raise RuntimeError('Telegram rejected the alert')
    print('BFN_TELEGRAM_OK')


def measure():
    paths = ['/', docker('info', '--format', '{{.DockerRootDir}}')]
    volumes = {}
    for path in paths:
        data = run('df', '-B1', '--output=source,avail,pcent', path)
        device, free, percent = data.splitlines()[-1].split()
        volumes[device] = (int(free), int(percent.rstrip('%')))
    return volumes


def level(pct):
    return max([n for n in LEVELS if n <= pct] or [0])


def report(volumes):
    state = read('alerts')
    for disk, (free, pct) in volumes.items():
        current = level(pct)
        print('BFN_DISK', disk, free, pct)
        if current == state.get(disk, 0):
            continue
        if current > state.get(disk, 0):
            title = '⚠️ BFN · Диск заполнен на ' + str(pct) + '%'
        else:
            title = '✅ BFN · На диске стало больше места'
        notify(f'{title}\n{disk} · занято {pct}% · свободно '
               f'{free / GIB:.2f} ГиБ')
        state[disk] = current
        write('alerts', state)


def require_space(volumes, minimum):
    for disk, (free, pct) in volumes.items():
        if free < minimum * GIB or pct >= 95:
            notify(f'⛔ BFN · Обновление остановлено до перезапуска.\n'
                   f'{disk} · занято {pct}% · свободно {free / GIB:.2f} ГиБ.'
                   f' Нужно от {minimum} ГиБ и менее 95% занятости.')
            raise SystemExit('Insufficient free space')
    print('BFN_SPACE_OK', minimum)


def tag(service, version):
    return f'bfn-restore-{service}:{version}'


def active():
    pair = {}
    for svc in SERVICES:
        cid = docker('compose', 'ps', '-q', svc)
        pair[svc] = docker('inspect', '--format', '{{.Image}}', cid)
    return pair


def inventory():
    listing = docker('image', 'ls', '--no-trunc', '--format',
                     '{{.Repository}}:{{.Tag}} {{.ID}}')
    return {ref: image for ref, image in
            (line.split() for line in listing.splitlines())
            if MANAGED.fullmatch(ref)}


def removable(images, keep, used):
    protected = {tag(s, keep) for s in SERVICES}
    if not protected.issubset(images):
        raise RuntimeError('Rollback pair incomplete')
    return [ref for ref, image in images.items()
            if MANAGED.fullmatch(ref) and ref not in protected
            and image not in used]


def cleanup():
    if read('pending'):
        print('BFN_CLEANUP_DEFERRED')
        return
    images = inventory()
    keep = read('rollback').get('version', 'before63')
    ids = docker('ps', '-aq').split()
    if not ids:
        raise RuntimeError('No containers')
    used = set(docker('inspect', '--format', '{{.Image}}', *ids).split())
    for ref in removable(images, keep, used):
        docker('image', 'rm', ref)
        print('BFN_REMOVED', ref)
    print('BFN_ROLLBACK_OK', keep)


def snapshot():
    if read('pending'):
        raise RuntimeError('Previous rollout not confirmed')
    pair = active()
    version = 'r' + str(time.time_ns())
    for service, image in pair.items():
        docker('tag', image, tag(service, version))
    write('pending', dict(version=version, pair=pair))
    print('BFN_SNAPSHOT_OK', version)


def healthy():
    docker('compose', 'exec', '-T', 'backend', 'python', 'manage.py',
           'shell', '-c', 'from django.db import connection; '
           'connection.ensure_connection()')
    run('curl', '-fsS', '--max-time', '10', '-o', '/dev/null',
        'https://www.blackfoxnutrition.ru/stats')


def confirm():
    pending = read('pending')
    for attempt in range(18):
        try:
            healthy()
            current = active()
            break
        except subprocess.SubprocessError:
            if attempt == 17:
                raise
            time.sleep(5)
    if current != pending['pair']:
        write('rollback', dict(version=pending['version']))
    write('pending', {})
    cleanup()


def main(mode):
    os.umask(0o077)
    ROOT.mkdir(exist_ok=True, mode=0o700)
    with (ROOT / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if mode == 'watch':
            report(measure())
        elif mode == 'clean':
            cleanup()
        elif mode == 'before':
            cleanup()
            healthy()
            require_space(measure(), 4)
        elif mode == 'switch':
            require_space(measure(), 2)
            snapshot()
        elif mode == 'confirm':
            confirm()
        else:
            raise ValueError('Unknown command')


if __name__ == '__main__':
    try:
        main(sys.argv[1])
    except Exception as exc:
        # Exceptions from Telegram may contain credentials in the URL.
        sys.exit('BFN guard failed: ' + type(exc).__name__)
