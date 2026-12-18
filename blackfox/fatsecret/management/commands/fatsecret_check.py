"""What our FatSecret key can do, for «Еда по фото».

Read-only: public food searches and a token request, nothing written to
anyone's diary and no client's token used. Prints a short report (no key,
no secret); the workflow sends it to the admin chat.
"""

import base64
import io

import requests
from django.core.management.base import BaseCommand
from rauth import OAuth1Session

from fatsecret.tools import BASE_URL, CONSUMER_KEY, CONSUMER_SECRET

TOKEN_URL = 'https://oauth.fatsecret.com/connect/token'
REST = 'https://platform.fatsecret.com/rest/'
SCOPES = ['basic', 'premier', 'barcode', 'localization', 'nlp',
          'image-recognition']


def short(data):
    """The error of a FatSecret answer, or None when it has none."""
    if not isinstance(data, dict):
        return 'не JSON'
    error = data.get('error')
    if error:
        return f"ошибка {error.get('code')}: {error.get('message')}"
    return None


def names(data):
    foods = (data.get('foods') or data.get('foods_search') or {})
    if 'results' in foods:
        foods = foods['results'] or {}
    found = foods.get('food') or []
    if isinstance(found, dict):
        found = [found]
    return ', '.join(f.get('food_name', '?') for f in found[:4]) or 'пусто'


def tiny_jpeg():
    from PIL import Image
    buffer = io.BytesIO()
    Image.new('RGB', (64, 64), (200, 160, 90)).save(buffer, 'JPEG')
    return base64.b64encode(buffer.getvalue()).decode()


class Command(BaseCommand):
    help = 'What the FatSecret key can do (read-only).'

    def handle(self, *args, **options):
        lines = []
        say = lines.append
        if not CONSUMER_KEY or not CONSUMER_SECRET:
            say('Ключ FatSecret на сервере не задан.')
            return self.finish(lines)
        self.oauth1(say)
        say('')
        tokens = self.oauth2(say)
        token = (tokens.get('nlp') or tokens.get('image-recognition')
                 or tokens.get('premier') or tokens.get('basic'))
        if token:
            self.recognition(say, token)
        return self.finish(lines)

    def oauth1(self, say):
        session = OAuth1Session(CONSUMER_KEY, CONSUMER_SECRET)

        def call(title, params):
            try:
                data = session.get(BASE_URL, params={**params,
                                                     'format': 'json'},
                                   timeout=20).json()
            except Exception as error:  # noqa: B902
                say(f'{title}: не ответил ({type(error).__name__})')
                return None
            problem = short(data)
            say(f'{title}: {problem or "работает"}')
            return None if problem else data

        say('== OAuth1 (как сейчас ходит дневник) ==')
        data = call('Поиск, англ. «chicken breast»',
                    {'method': 'foods.search',
                     'search_expression': 'chicken breast',
                     'max_results': 4})
        if data:
            say(f'  нашлось: {names(data)}')
        data = call('Поиск, рус. «гречка» без региона',
                    {'method': 'foods.search', 'search_expression': 'гречка',
                     'max_results': 4})
        if data:
            say(f'  нашлось: {names(data)}')
        data = call('Поиск v3, регион RU, язык ru, «гречка отварная»',
                    {'method': 'foods.search.v3',
                     'search_expression': 'гречка отварная',
                     'region': 'RU', 'language': 'ru', 'max_results': 4})
        if data:
            say(f'  нашлось: {names(data)}')
        data = call('Поиск v3, регион RU, «творог 5%»',
                    {'method': 'foods.search.v3',
                     'search_expression': 'творог 5%',
                     'region': 'RU', 'language': 'ru', 'max_results': 4})
        if data:
            say(f'  нашлось: {names(data)}')
        call('Штрихкод (4600494000035)',
             {'method': 'food.find_id_for_barcode',
              'barcode': '4600494000035'})
        call('Автодополнение, RU',
             {'method': 'foods.autocomplete.v2', 'expression': 'кури',
              'region': 'RU', 'language': 'ru'})

    def oauth2(self, say):
        say('== OAuth2: какие области выдаёт ключ ==')
        granted = []
        for scope in SCOPES:
            try:
                answer = requests.post(
                    TOKEN_URL, auth=(CONSUMER_KEY, CONSUMER_SECRET),
                    data={'grant_type': 'client_credentials',
                          'scope': scope}, timeout=20)
                body = answer.json()
            except Exception as error:  # noqa: B902
                say(f'{scope}: не ответил ({type(error).__name__})')
                continue
            if answer.status_code == 200 and body.get('access_token'):
                granted.append((scope, body['access_token']))
                say(f'{scope}: выдана')
            else:
                say(f"{scope}: нет ({answer.status_code} "
                    f"{body.get('error', '')})")
        return dict(granted)

    def recognition(self, say, token):
        say('')
        say('== Распознавание (OAuth2) ==')
        headers = {'Authorization': f'Bearer {token}'}
        self.rest(say, 'Фраза «2 яйца и тост»',
                  REST + 'natural-language-processing/v1', headers,
                  {'user_input': '2 яйца и тост с маслом',
                   'region': 'RU', 'language': 'ru'})
        self.rest(say, 'Фото (пустая картинка, проверка доступа)',
                  REST + 'image-recognition/v2', headers,
                  {'image_b64': tiny_jpeg(), 'region': 'RU',
                   'language': 'ru'})

    def rest(self, say, title, url, headers, body):
        try:
            answer = requests.post(url, json=body, headers=headers,
                                   timeout=30)
            data = answer.json()
        except Exception as error:  # noqa: B902
            say(f'{title}: не ответил ({type(error).__name__})')
            return
        problem = short(data)
        if problem:
            say(f'{title}: {problem}')
            return
        foods = data.get('food_response') or []
        found = ', '.join(f.get('food_entry_name') or f.get('food_name', '?')
                          for f in foods[:4])
        say(f'{title}: работает ({answer.status_code}) '
            f'{found or "блюд не нашлось"}')

    def finish(self, lines):
        self.stdout.write('\n'.join(lines))
