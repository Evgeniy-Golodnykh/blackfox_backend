import base64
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
        data = run('sudo', '-n', 'df', '-B1',
                   '--output=source,avail,pcent', path)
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


MIB = 1024 ** 2
PG_RESERVE = GIB
SYSTEM = 256 * MIB
DIGEST = re.compile(r'sha256:[a-f0-9]{64}')


def chains(ids):
    return {tuple(ids[:i + 1]) for i in range(len(ids))}


def estimate(plan, cached):
    if set(plan) != set(SERVICES):
        raise ValueError('Incomplete release')
    download = unpack = 0
    seen = set(cached)
    for item in plan.values():
        if not (item['layers'] and DIGEST.fullmatch(item['config'])
                and DIGEST.fullmatch(item['digest'])):
            raise ValueError('Invalid image')
        prefix = ()
        for diff, packed, raw in item['layers']:
            if not (DIGEST.fullmatch(diff) and type(packed) is int
                    and type(raw) is int and min(packed, raw) > 0):
                raise ValueError('Invalid layer')
            prefix += (diff,)
            if prefix not in seen:
                download += packed
                unpack += raw
                seen.add(prefix)
    # Budget for simultaneous compressed blobs, unpacked content,
    # filesystem blocks, image metadata and temporary writes.
    overhead = (unpack + 4) // 5 + 64 * MIB
    return download, unpack, overhead


def require_space(volumes, costs):
    packed, raw, extra = costs
    need = PG_RESERVE + SYSTEM + packed + raw + extra
    print('BFN_BYTES packed unpack overhead reserved total',
          packed, raw, extra, PG_RESERVE + SYSTEM, need)
    for disk, (free, pct) in volumes.items():
        if free < need or pct >= 95:
            notify(f'⛔ BFN · Обновление остановлено до перезапуска.\n'
                   f'{disk} · занято {pct}% · свободно {free / GIB:.2f} ГиБ.'
                   f' Нужно {need / GIB:.2f} ГиБ и менее 95% занятости.\n'
                   f'Загрузка {packed / MIB:.0f} МиБ, '
                   f'распаковка {raw / MIB:.0f} МиБ. '
                   f'Резерв PostgreSQL {PG_RESERVE / MIB:.0f} МиБ.')
            raise SystemExit('Insufficient free space')
    print('BFN_SPACE_OK', need)


def check_database():
    services = docker('compose', 'ps', '--services').split()
    db, = [s for s in services if s in ('postgres', 'db', 'database')]
    usage = docker('compose', 'exec', '-T', db, 'sh', '-ec',
                   'df -Pk "${PGDATA:-/var/lib/postgresql/data}"')
    row = usage.splitlines()[-1].split()
    if int(row[3]) * 1024 < PG_RESERVE or int(row[4].rstrip('%')) >= 95:
        notify('⛔ BFN · Недостаточно места на диске PostgreSQL.')
        raise SystemExit('PostgreSQL disk full')


def targets(plan):
    cached = set()
    refs = {}
    for svc in SERVICES:
        cid = docker('compose', 'ps', '-q', svc)
        ref = docker('inspect', '--format', '{{.Config.Image}}', cid)
        if ':' not in ref.split('/')[-1]:
            ref += ':latest'
        if not ref.endswith(':latest') or '@' in ref:
            raise ValueError('Expected tagged Compose image')
        refs[svc] = ref
    # Include verified layers left by an interrupted pull or a rollback.
    for image in set(docker('image', 'ls', '-aq', '--no-trunc').split()):
        ids = docker('image', 'inspect', '--format',
                     '{{json .RootFS.Layers}}', image)
        cached.update(chains(json.loads(ids) or []))
    return refs, estimate(plan, cached)


def release(plan):
    if read('pending'):
        raise RuntimeError('Previous rollout not confirmed')
    cleanup()
    healthy()
    refs, costs = targets(plan)
    if '--pull' not in docker('compose', 'up', '--help'):
        raise RuntimeError('Compose needs pull policy support')
    check_database()
    require_space(measure(), costs)
    verified = {}
    for svc, ref in refs.items():
        item = plan[svc]
        pinned = ref[:-7] + '@' + item['digest']
        subprocess.run(['sudo', '-n', 'docker', 'pull', pinned],
                       timeout=600, check=True)
        info = docker('image', 'inspect', '--format',
                      '{{.Id}} {{json .RootFS.Layers}}', pinned)
        # Docker's containerd store returns the manifest ID. Classic
        # storage returns the config ID. Always compare every diff ID.
        identity, ids = info.split(' ', 1)
        if (identity not in (item['config'], item['digest'])
                or json.loads(ids) != [x[0] for x in item['layers']]):
            raise ValueError('Unexpected image')
        verified[svc] = identity
    healthy()
    check_database()
    require_space(measure(), (0, 0, 0))
    snapshot()
    for svc, ref in refs.items():
        docker('tag', verified[svc], ref)


def tag(service, version):
    return f'bfn-restore-{service}:{version}'


def active():
    pair = {}
    for svc in SERVICES:
        cid = docker('compose', 'ps', '-q', svc)
        pair[svc] = docker('inspect', '--format', '{{.Image}}', cid)
    return pair


def removable(images, keep, used):
    protected = {tag(s, keep) for s in SERVICES}
    if not protected.issubset(images):
        raise RuntimeError('Rollback pair incomplete')
    return [ref for ref, image in images.items()
            if MANAGED.fullmatch(ref) and ref not in protected
            and image not in used]


REPOS = {'evgenferrum/blackfox', 'fayustovna/app-bfn-web'}
LABEL = 'ru.blackfoxnutrition.service'


def details(image):
    # Never log Config.Env, command arguments or registry credentials.
    fields = ('.Id', '.RepoTags', '.RepoDigests',
              '(index .Config "Labels")', '.Size', '(index . "Parent")')
    fmt = '[' + ','.join('{{json ' + f + '}}' for f in fields) + ']'
    values = json.loads(docker('image', 'inspect', '--format', fmt, image))
    identity, tags, digests, labels, size, parent = values
    if identity != image or not DIGEST.fullmatch(image):
        raise RuntimeError('Image ID changed')
    return dict(tags=tags or [], digests=digests or [], size=size,
                parent=parent, service=(labels or {}).get(LABEL))


def orphan(data):
    # The containerd store can report repo@sha256 references as tags.
    # Keep any named tag and reject ambiguous or foreign references.
    repos = set()
    for ref in list(data['tags']) + list(data['digests']):
        repo, _, digest = ref.partition('@')
        if not DIGEST.fullmatch(digest):
            return False
        repos.add(repo)
    if repos:
        return repos.issubset(REPOS)
    return data['service'] in SERVICES


def collect():
    ids = docker('ps', '-aq').split()
    if not ids:
        raise RuntimeError('No containers')
    used = set(docker('inspect', '--format', '{{.Image}}', *ids).split())
    if not used or not set(active().values()).issubset(used):
        raise RuntimeError('Missing active release')
    all_ids = docker('image', 'ls', '-aq', '--no-trunc').split()
    rows = {key: details(key) for key in sorted(set(all_ids))}
    tags = {ref: key for key, row in rows.items() for ref in row['tags']}
    keep = read('rollback').get('version', 'before63')
    stale = removable(tags, keep, used)
    protected = used | {tags[tag(s, keep)] for s in SERVICES}
    parents = {row['parent'] for row in rows.values()}
    candidates = []
    for key, row in rows.items():
        reason = 'preserved'
        if key in protected:
            reason = 'container' if key in used else 'rollback'
        elif key in parents:
            reason = 'parent'
        elif orphan(row):
            reason = 'unused-bfn'
            candidates.append(key)
        print('BFN_IMAGE', key, row['size'], reason, *row['tags'])
    return stale, candidates


def cleanup(audit=False):
    if read('pending'):
        print('BFN_CLEANUP_DEFERRED')
        return
    stale, candidates = collect()
    if audit:
        # Show Docker's shared and unique sizes separately, without
        # disclosing the container command lines from the next section.
        usage = docker('system', 'df', '-v')
        for section in usage.split('\n\n'):
            if 'UNIQUE SIZE' in section and 'IMAGE ID' in section:
                print('BFN_USAGE', section)
                break
        print('BFN_WOULD_REMOVE', *stale, *candidates)
        return
    for ref in stale:
        docker('image', 'rm', '--no-prune', ref)
        print('BFN_REMOVED', ref)
    for key in candidates:
        # Recheck tags. Docker also rejects in-use images without --force.
        if orphan(details(key)):
            docker('image', 'rm', '--no-prune', key)
            print('BFN_REMOVED', key)
    print('BFN_ROLLBACK_OK')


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
        elif mode == 'audit':
            cleanup(audit=True)
        elif mode == 'clean':
            before = measure()
            cleanup()
            for disk, (free, pct) in measure().items():
                if disk in before:
                    print('BFN_FREE_DELTA', disk, free - before[disk][0])
                print('BFN_DISK', disk, free, pct)
        elif mode == 'release':
            release(json.loads(base64.b64decode(os.environ['BFN_PLAN'],
                                                validate=True)))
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
