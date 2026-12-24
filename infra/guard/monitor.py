"""Run once a minute on the Compose host, independently of Django."""
from collections import Counter
import fcntl
import json
import os
import re
import subprocess
import time

import guard

BASE = 'https://www.blackfoxnutrition.ru'
WINDOW = 300
CODES = ('502', '503', '504')
ROW = re.compile(r'^BFN ([0-9]+[.][0-9]+) (api|page|asset|js) (\d{3}) ')


def recent(lines, now):
    counts = Counter()
    for line in lines:
        match = ROW.match(line)
        if match and 0 <= now - float(match[1]) < WINDOW:
            counts[match[3]] += 1
    return counts


def get(path):
    started = time.monotonic()
    return checked_response(started, subprocess.check_output([
        'curl', '-fsS', '--max-time', '9', '--compressed', BASE + path,
    ], timeout=11, stderr=subprocess.DEVNULL))


def checked_response(started, body):
    if time.monotonic() - started > 5:
        raise TimeoutError
    return body


def site(recheck=False):
    html = get('/training')
    bundle = re.search(rb'src="(/_expo/static/js/web/__common-[a-f0-9]+'
                       rb'[.]js)"', html)
    if not bundle:
        return False
    # Sample the full compressed bundle once per five minutes. A HEAD
    # request cannot catch a connection lost midway through a 200 response.
    if recheck or int(time.time() // 60) % 5 == 0:
        js = get(bundle[1].decode())
        if len(js) < 1024 or js.lstrip().startswith(b'<'):
            return False
    return True


def api():
    return isinstance(json.loads(get('/api/coaches/')), (list, dict))


def failed(check):
    try:
        return not check()
    except (OSError, ValueError, subprocess.SubprocessError):
        return True


def log_counts():
    # The stock nginx image links access.log to stdout. Only tail
    # regular files when the host mounts a separate access log.
    if guard.docker('compose', 'exec', '-T', 'nginx', 'sh', '-c',
                    'if [ -f /var/log/nginx/access.log ] && '
                    '[ ! -L /var/log/nginx/access.log ]; then echo file; fi'):
        lines = guard.docker('compose', 'exec', '-T', 'nginx', 'tail',
                             '-n', '10000', '/var/log/nginx/access.log')
    else:
        lines = guard.docker('compose', 'logs', '--no-log-prefix',
                             '--no-color', '--since', '5m', '--tail',
                             '10000', 'nginx')
    return recent(lines.splitlines(), time.time())


def evaluate(state, counts, web_bad, api_bad):
    reasons = []
    for key, bad, label in (
        ('web', web_bad, 'Сайт или JavaScript'),
        ('api', api_bad, 'API'),
        ('log', not counts, 'Нет свежих записей Nginx'),
    ):
        state[key] = state.get(key, 0) + 1 if bad else 0
        if state[key] >= 2:
            reasons.append(label)
    if sum(counts[k] for k in CODES) >= 3:
        reasons.append('За 5 минут ' + ', '.join(
            f'{k} — {counts[k]}' for k in CODES))
    return reasons


def transition(state, reasons):
    state['clear'] = 0 if reasons else state.get('clear', 0) + 1
    if reasons and not state.get('alerted'):
        guard.notify('⚠️ BFN · Проблемы с доступностью\n'
                     + '\n'.join(reasons))
        state['alerted'] = True
    elif state.get('alerted') and state['clear'] >= 2:
        guard.notify('✅ BFN · Доступность восстановлена')
        state['alerted'] = False


def watch():
    state = guard.read('availability')
    web_bad = failed(lambda: site(bool(state.get('web'))))
    api_bad = failed(api)
    try:
        counts = log_counts()
    except (OSError, ValueError, subprocess.SubprocessError):
        counts = Counter()
    print('BFN availability', web_bad, api_bad, dict(counts))
    reasons = evaluate(state, counts, web_bad, api_bad)
    try:
        transition(state, reasons)
    except Exception:
        # A transport exception can contain the bot URL. Never log it.
        print('Telegram unavailable, will retry if still relevant')
        raise SystemExit(1) from None
    finally:
        guard.write('availability', state)


if __name__ == '__main__':
    os.umask(0o077)
    guard.ROOT.mkdir(exist_ok=True, mode=0o700)
    with (guard.ROOT / 'monitor.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(0)
        watch()
