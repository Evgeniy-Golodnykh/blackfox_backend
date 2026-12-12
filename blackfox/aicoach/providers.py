"""The AI service behind Блэк, chosen by settings.AI_PROVIDER.

  ''      — off: Блэк is hidden in the app (the default);
  'fake'  — a stand-in that answers from the brief by rules, for local
            work and tests; never for real clients;
  'openai'— OpenAI (ChatGPT), with AI_API_KEY; AI_MODEL picks the model
            and AI_BASE_URL a compatible gateway in front of it.

Every provider has `complete(system, messages, brief) → str`: the
system prompt, the conversation as [{'role': 'user'|'assistant',
'content': str}], and the brief (context.build) for the stand-in."""

import json
import logging
import re

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """The service failed or is not configured."""


def name():
    return (getattr(settings, 'AI_PROVIDER', '') or '').strip().lower()


def get():
    provider = name()
    if provider == 'fake':
        return FakeProvider()
    if provider == 'openai':
        if not getattr(settings, 'AI_API_KEY', ''):
            raise ProviderError('Нет ключа AI_API_KEY.')
        return OpenAIProvider()
    if not provider:
        raise ProviderError('Блэк выключен.')
    raise ProviderError(f'Неизвестный сервис ИИ: {provider}.')


def _figures(text, label):
    """The last «label 68/120» pair in the brief → (68, 120) or None."""

    found = re.findall(label + r' (\d+)/(\d+)', text)
    return tuple(map(int, found[-1])) if found else None


class FakeProvider:
    """Answers like Блэк would, from the brief's figures — so the app can
    be built and checked without a key. Clearly a stand-in: every reply
    is made by rules, not by a model."""

    def complete(self, system, messages, brief=None):
        text = (brief or {}).get('text', '')
        name = (brief or {}).get('name') or ''
        last = messages[-1]['content'].lower() if messages else ''
        protein = _figures(text, 'белок')
        if 'PLAN' in system:
            return json.dumps(self.plan(name, protein, text),
                              ensure_ascii=False)
        if not messages or messages[-1]['role'] != 'user':
            return json.dumps(self.opener(name, protein, text),
                              ensure_ascii=False)
        asks_norm = any(w in last for w in ('калори', 'норм', 'подня',
                                            'добав'))
        if asks_norm and 'белок' not in last:
            return json.dumps({
                'text': 'Норму меняет тренер — я передам ему вопрос вместе '
                        'с цифрами. Пока попробуйте перенести часть калорий '
                        'с обеда на ужин.',
                'chips': ['Хорошо', 'Чем перекусить вечером?'],
                'remember': ['Вечером часто голоден(на)']
                if 'голод' in last else [],
                'handoff': 'Прошу пересмотреть норму калорий: вечером '
                           'голодно. ' + (
                               f'Белок в среднем {protein[0]} г из '
                               f'{protein[1]}.' if protein else ''),
            }, ensure_ascii=False)
        if 'белок' in last or 'съесть' in last or 'ужин' in last:
            left = max(protein[1] - protein[0], 0) if protein else 60
            return json.dumps({
                'text': f'До нормы белка сегодня **{left} г**. Проще всего '
                        'так:\n- творог 5% 200 г — **+34 г**\n- куриная '
                        'грудка 150 г к ужину — **+35 г**',
                'chips': ['А если без мяса?', 'Сколько это калорий?'],
                'remember': [], 'handoff': None,
            }, ensure_ascii=False)
        return json.dumps({
            'text': 'Понял. Держим курс: белок в каждый приём пищи и вода '
                    'в течение дня. Что-то ещё подсказать?',
            'chips': ['Что на ужин?', 'Как идёт неделя?'],
            'remember': [], 'handoff': None,
        }, ensure_ascii=False)

    def opener(self, name, protein, text):
        hello = f'Привет, {name} 👋' if name else 'Привет 👋'
        body = (f'Вчера белок **{protein[0]} из {protein[1]} г**.'
                if protein else 'Загляните в дневник — внесём день вместе.')
        return {'text': f'{hello}\n\n{body} Как самочувствие сегодня?',
                'chips': ['Всё хорошо', 'Устал(а)', 'Чем добрать белок?'],
                'remember': [], 'handoff': None}

    def plan(self, name, protein, text):
        return {
            'greeting': f'Доброе утро, {name} 👋' if name else 'Доброе утро 👋',
            'yesterday': (f'Белок **{protein[0]} из {protein[1]} г**.'
                          if protein else 'Вчера дневник пустой.'),
            'workout': None,
            'todo': ['Белок в каждый приём пищи.', 'Вода — 2 литра.',
                     'Сон с 23:00.'],
            'question': 'Как спалось?',
            'chips': ['Выспался(ась)', 'Плохо спал(а)', 'Что на завтрак?'],
        }


class OpenAIProvider:
    """OpenAI's Chat Completions, answering in JSON. Only the system
    prompt (with the brief) and the conversation go out — never the
    client's e-mail, phone or questionnaire health answers. `usage` holds
    the last call's tokens, to count the month's spend."""

    TIMEOUT = 45

    def __init__(self):
        self.usage = None

    def complete(self, system, messages, brief=None):
        base = (getattr(settings, 'AI_BASE_URL', '')
                or 'https://api.openai.com/v1').rstrip('/')
        body = {
            'model': settings.AI_MODEL,
            'messages': [{'role': 'system', 'content': system}] + [
                {'role': m['role'], 'content': m['content']}
                for m in messages],
            'response_format': {'type': 'json_object'},
            'max_completion_tokens': settings.AI_MAX_TOKENS,
        }
        reasoning = getattr(settings, 'AI_REASONING', '')
        if reasoning and reasoning != 'none':
            body['reasoning_effort'] = reasoning
        try:
            response = requests.post(
                f'{base}/chat/completions', json=body, timeout=self.TIMEOUT,
                headers={'Authorization': f'Bearer {settings.AI_API_KEY}'})
        except requests.RequestException as error:
            logger.warning('Блэк: OpenAI unreachable: %s',
                           type(error).__name__)
            raise ProviderError('Сервис ИИ недоступен.') from error
        if response.status_code != 200:
            # The status and the error's code only: the body may echo the
            # request back.
            try:
                code = response.json().get('error', {}).get('code')
            except ValueError:
                code = None
            logger.warning('Блэк: OpenAI answered %s (%s)',
                           response.status_code, code)
            raise ProviderError('Сервис ИИ не ответил.')
        try:
            data = response.json()
            text = data['choices'][0]['message']['content'] or ''
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise ProviderError('Непонятный ответ сервиса ИИ.') from error
        usage = data.get('usage') or {}
        self.usage = (int(usage.get('prompt_tokens') or 0),
                      int(usage.get('completion_tokens') or 0))
        if not text.strip():
            raise ProviderError('Пустой ответ сервиса ИИ.')
        return text
