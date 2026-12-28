"""Фокс, the AI coach: the conversation, what he remembers about the
client, the day's plan and the questions he hands to the live coach.

Only the client and the admins see the conversation; the coach gets what
the client chose to send (AiHandoff)."""

from django.conf import settings
from django.db import models


class AiMessage(models.Model):
    """One line of the conversation."""

    sources = models.JSONField(default=list, blank=True)

    class Role(models.TextChoices):
        USER = 'user', 'клиент'
        COACH = 'coach', 'Фокс'

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='ai_messages',
                             verbose_name='клиент')
    role = models.CharField(max_length=5, choices=Role.choices,
                            verbose_name='кто')
    text = models.TextField(max_length=4000, verbose_name='текст')
    # Suggested replies under Фокс's message.
    chips = models.JSONField(default=list, blank=True,
                             verbose_name='кнопки-ответы')
    # A short text for the live coach, offered to the client to send.
    handoff = models.TextField(blank=True, default='', max_length=600,
                               verbose_name='предложено передать тренеру')
    # Фокс wrote first (the day's opener), not in answer to the client.
    opener = models.BooleanField(default=False, verbose_name='первым')
    feedback = models.SmallIntegerField(null=True, blank=True,
                                        verbose_name='оценка (1 / −1)')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ('created_at', 'id')
        verbose_name = 'сообщение Фокса'
        verbose_name_plural = 'Фокс: сообщения'

    def __str__(self):
        return f'{self.user} · {self.role} · {self.text[:40]}'


class AiMemory(models.Model):
    """A fact Фокс keeps in mind, or something he and the client agreed
    to try for a while (`agreement`, until `until`); the client sees and
    can delete each."""

    class Source(models.TextChoices):
        MANUAL = 'manual', 'вручную'
        QUESTIONNAIRE = 'questionnaire', 'из анкеты'
        CHAT = 'chat', 'из разговора'

    class Kind(models.TextChoices):
        ABOUT = 'about', 'о себе'
        FOOD = 'food', 'еда и вкусы'
        ROUTINE = 'routine', 'режим и тренировки'
        LIMIT = 'limit', 'ограничения'
        AGREEMENT = 'agreement', 'договорённость'

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='ai_memory',
                             verbose_name='клиент')
    text = models.CharField(max_length=200, verbose_name='факт')
    source = models.CharField(max_length=13, choices=Source.choices,
                              default=Source.CHAT, verbose_name='откуда')
    kind = models.CharField(max_length=10, choices=Kind.choices,
                            default=Kind.ABOUT, verbose_name='о чём')
    # An agreement holds till this day, then Фокс asks how it went.
    until = models.DateField(null=True, blank=True, verbose_name='до')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('created_at', 'id')
        verbose_name = 'факт Фокса'
        verbose_name_plural = 'Фокс: память'

    def __str__(self):
        return self.text


class AiSummary(models.Model):
    """The conversation before the last messages, in a few lines — so
    Фокс keeps the thread of weeks of talk without sending it all.
    `upto` is the last message folded in."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL,
                                on_delete=models.CASCADE,
                                related_name='ai_summary')
    text = models.TextField(max_length=2000, blank=True, default='',
                            verbose_name='коротко о прошлых разговорах')
    upto = models.PositiveIntegerField(default=0,
                                       verbose_name='по сообщение')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'сводка разговора'
        verbose_name_plural = 'Фокс: сводки разговоров'

    def __str__(self):
        return self.text[:60]


class AiPrefs(models.Model):
    """What Фокс may look at."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL,
                                on_delete=models.CASCADE,
                                related_name='ai_prefs')
    revision = models.PositiveIntegerField(default=0)
    suggest_memory = models.BooleanField(default=True)
    use_devices = models.BooleanField(default=False)
    use_diary = models.BooleanField(default=True,
                                    verbose_name='дневник и вес')
    use_programs = models.BooleanField(default=True,
                                       verbose_name='тренировки')
    use_questionnaire = models.BooleanField(default=True,
                                            verbose_name='анкета')

    class Meta:
        verbose_name = 'настройки Фокса'
        verbose_name_plural = 'Фокс: настройки'


class AiPlan(models.Model):
    """«План на день», made once a day and kept."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='ai_plans')
    date = models.DateField(verbose_name='день')
    data = models.JSONField(verbose_name='план')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'план на день'
        verbose_name_plural = 'Фокс: планы на день'
        constraints = [models.UniqueConstraint(
            fields=('user', 'date'), name='one_ai_plan_a_day')]


class AiHandoff(models.Model):
    """A question the client sent to the live coach through Фокс."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='ai_handoffs',
                             verbose_name='клиент')
    coach = models.ForeignKey(settings.AUTH_USER_MODEL,
                              on_delete=models.SET_NULL, null=True,
                              related_name='ai_questions',
                              verbose_name='тренер')
    message = models.ForeignKey(AiMessage, on_delete=models.SET_NULL,
                                null=True, blank=True,
                                related_name='handoffs')
    text = models.TextField(max_length=600, verbose_name='текст')
    created_at = models.DateTimeField(auto_now_add=True)
    seen_at = models.DateTimeField(null=True, blank=True,
                                   verbose_name='тренер открыл')

    class Meta:
        ordering = ('-created_at',)
        verbose_name = 'вопрос тренеру через Фокса'
        verbose_name_plural = 'Фокс: вопросы тренеру'


class AiUsage(models.Model):
    """One call to the AI service: tokens in and out, to keep the month's
    spend under AI_MONTHLY_BUDGET_USD."""

    scenario = models.CharField(max_length=32, blank=True, default='')

    class Kind(models.TextChoices):
        REPLY = 'reply', 'Ответ'
        OPENER = 'opener', 'Первое сообщение дня'
        PLAN = 'plan', 'План на день'
        PROGRAM = 'program', 'Оформление программы'
        SUMMARY = 'summary', 'Сводка разговора'
        LABS = 'labs', 'Распознавание анализов'
        MEALS = 'meals', 'Еда по фото'

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='ai_usage')
    kind = models.CharField(max_length=10, choices=Kind.choices)
    model = models.CharField(max_length=60, blank=True)
    tokens_in = models.PositiveIntegerField(default=0)
    tokens_out = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6,
                                   default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ('-created_at',)
        verbose_name = 'Расход ИИ'
        verbose_name_plural = 'Расход ИИ'

    def __str__(self):
        return (f'{self.user} · {self.kind} · '
                f'{self.tokens_in}/{self.tokens_out}')


class AgreementProgress(models.Model):
    """One bounded calendar per agreement. Device readings stay at source."""
    agreement = models.OneToOneField(
        AiMemory, related_name='progress', on_delete=models.CASCADE)
    start = models.DateField()
    metric = models.CharField(max_length=12, default='manual')
    weekdays = models.BooleanField(default=False)
    marks = models.JSONField(default=dict)
    feedback = models.CharField(max_length=12, blank=True)
    closed = models.BooleanField(default=False)


class CoachAdvice(models.Model):
    author = models.ForeignKey(settings.AUTH_USER_MODEL,
                               related_name='advice_sent',
                               on_delete=models.CASCADE)
    client = models.ForeignKey(settings.AUTH_USER_MODEL,
                               related_name='advice_received',
                               on_delete=models.CASCADE)
    sent = models.DateTimeField(auto_now_add=True)
    topic = models.CharField(max_length=20)
    text = models.TextField()
    proposal = models.JSONField(null=True)
    status = models.CharField(max_length=16, default='sent')
    reply = models.TextField(blank=True)
    goal = models.OneToOneField('AiMemory', null=True,
                                on_delete=models.SET_NULL)
    delivery_id = models.CharField(max_length=80, null=True, blank=True)
    answered = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('author', 'delivery_id'),
                                    name='unique_coach_advice_delivery'),
        ]
