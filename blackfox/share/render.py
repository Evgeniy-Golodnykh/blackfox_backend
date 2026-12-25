"""Draw a «Поделиться» picture: headless Chromium opens
share/template/share.html, calls window.renderShare(data) and screenshots
#sticker as a PNG with a transparent background (1100 px wide).

A browser for each picture, closed right after: the server has little
memory, and a Chromium kept in every worker process can starve the
database. Pictures are kept in the cache, so a repeat costs nothing.
Any failure returns None.
"""

import fcntl
import hashlib
import json
import logging
from pathlib import Path

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

TEMPLATE = Path(__file__).resolve().parent / 'template' / 'share.html'
SCALE = 2.5  # 440 CSS px → 1100 px
CACHE_SECONDS = 10 * 60
# One picture at a time across the worker processes: two Chromiums at once
# is the most memory this needs.
LOCK_FILE = '/tmp/blackfox-share.lock'


def _draw(data):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=settings.CARD_CHROMIUM_PATH or None,
            args=['--no-sandbox', '--disable-dev-shm-usage'],
        )
        try:
            page = browser.new_page(viewport={'width': 520, 'height': 900},
                                    device_scale_factor=SCALE)
            page.add_init_script('window.__SHARE_EXTERNAL__ = true')
            page.goto(TEMPLATE.as_uri())
            page.evaluate('data => window.renderShare(data)', data)
            return page.locator('#sticker').screenshot(
                type='png', omit_background=True)
        finally:
            browser.close()


def render(data):
    """PNG bytes, or None if it couldn't be drawn. The same numbers give
    the same picture, so it's kept for a few minutes."""

    key = 'share:accent100:' + hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode(),
    ).hexdigest()
    png = cache.get(key)
    if png:
        return png
    try:
        with open(LOCK_FILE, 'w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            png = _draw(data)
    except Exception as err:
        logger.warning('Share picture failed: %s', type(err).__name__)
        return None
    cache.set(key, png, CACHE_SECONDS)
    return png
