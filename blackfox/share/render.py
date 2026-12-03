"""Draw a «Поделиться» picture: headless Chromium opens
share/template/share.html, calls window.renderShare(data) and screenshots
#sticker as a PNG with a transparent background (1100 px wide).

One browser per worker process, started on the first picture and reused —
a cold start takes about a second. Any failure returns None.
"""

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

_state = {'playwright': None, 'browser': None}


def _browser():
    if _state['browser'] is None or not _state['browser'].is_connected():
        from playwright.sync_api import sync_playwright

        if _state['playwright'] is None:
            _state['playwright'] = sync_playwright().start()
        _state['browser'] = _state['playwright'].chromium.launch(
            executable_path=settings.CARD_CHROMIUM_PATH or None,
            args=['--no-sandbox', '--disable-dev-shm-usage'],
        )
    return _state['browser']


def _draw(data):
    page = _browser().new_page(viewport={'width': 520, 'height': 900},
                               device_scale_factor=SCALE)
    try:
        page.add_init_script('window.__SHARE_EXTERNAL__ = true')
        page.goto(TEMPLATE.as_uri())
        page.evaluate('data => window.renderShare(data)', data)
        return page.locator('#sticker').screenshot(type='png',
                                                   omit_background=True)
    finally:
        page.close()


def render(data):
    """PNG bytes, or None if it couldn't be drawn. The same numbers give
    the same picture, so it's kept for a few minutes."""

    key = 'share:' + hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False).encode(),
    ).hexdigest()
    png = cache.get(key)
    if png:
        return png
    try:
        png = _draw(data)
    except Exception as err:
        logger.warning('Share picture failed: %s', type(err).__name__)
        _state['browser'] = None  # start afresh next time
        return None
    cache.set(key, png, CACHE_SECONDS)
    return png
