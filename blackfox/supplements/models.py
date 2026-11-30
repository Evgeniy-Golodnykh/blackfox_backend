"""The client's own supplement schedule: what they take, how much and at
which part of the day, and a tick per day — from the app or from the
bot's «Принял / Пропустить». The reference (what each supplement does,
the doses research supports) lives in the app."""

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models

TIME = RegexValidator(r'^([01]\d|2[0-3]):[0-5]\d$', 'Время в формате ЧЧ:ММ.')


class Slot(models.TextChoices):
    MORNING = 'morning', 'утром'
    DAY = 'day', 'днём'
    PRE = 'pre', 'перед тренировкой'
    EVENING = 'evening', 'вечером'


class SupplementSettings(models.Model):
    """When each part of the day is, for the reminders (the client's time
    zone is the bot's), and whether to remind at all."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL,
                                on_delete=models.CASCADE,
                                related_name='supplement_settings',
                                verbose_name='клиент')
    morning = models.CharField(max_length=5, default='08:00',
                               validators=[TIME], verbose_name='утром')
    day = models.CharField(max_length=5, default='13:00',
                           validators=[TIME], verbose_name='днём')
    pre = models.CharField(max_length=5, default='18:00', validators=[TIME],
                           verbose_name='перед тренировкой')
    evening = models.CharField(max_length=5, default='21:00',
                               validators=[TIME], verbose_name='вечером')
    reminders = models.BooleanField(default=True,
                                    verbose_name='напоминать в Telegram')
    hidden = models.BooleanField(
        default=False, verbose_name='блок скрыт',
        help_text='«Не принимаю» — блок БАД не показывается на главной, '
                  'пока не придёт рекомендация тренера.')

    class Meta:
        verbose_name = 'Время приёма'
        verbose_name_plural = 'Время приёма'

    def __str__(self):
        return f'{self.user}: приём БАД'

    def time_of(self, slot):
        return getattr(self, slot)


class SupplementItem(models.Model):
    """One supplement at one part of the day (one taken twice a day — two
    rows). A coach's recommendation is «offered» until the client adds it
    («active») or says «not now» («declined»). A supplement not in the
    app's reference has a code starting with «custom»."""

    class State(models.TextChoices):
        ACTIVE = 'active', 'в приёме'
        OFFERED = 'offered', 'рекомендован, ждёт ответа'
        DECLINED = 'declined', 'клиент отказался'

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='supplement_items',
                             verbose_name='клиент')
    code = models.SlugField(max_length=30, verbose_name='код',
                            help_text='Из справочника приложения: creatine, '
                                      'vitamin_d…')
    name = models.CharField(max_length=60, verbose_name='название')
    dose = models.CharField(max_length=60, blank=True, default='',
                            verbose_name='доза')
    slot = models.CharField(max_length=8, choices=Slot.choices,
                            verbose_name='когда')
    note = models.CharField(max_length=200, blank=True, default='',
                            verbose_name='заметка')
    state = models.CharField(max_length=8, choices=State.choices,
                             default=State.ACTIVE, verbose_name='статус')
    recommended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name='+', verbose_name='рекомендовал')
    comment = models.CharField(max_length=200, blank=True, default='',
                               verbose_name='комментарий тренера')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']
        verbose_name = 'Добавка в приёме'
        verbose_name_plural = 'Добавки в приёме'
        constraints = [models.UniqueConstraint(
            fields=['user', 'code', 'slot'], name='unique_supplement_slot')]

    def __str__(self):
        return f'{self.user} · {self.name} {self.get_slot_display()}'


class SupplementLog(models.Model):
    """Taken or skipped, one row per supplement per day."""

    class Status(models.TextChoices):
        TAKEN = 'taken', 'принял'
        SKIPPED = 'skipped', 'пропустил'

    item = models.ForeignKey(SupplementItem, on_delete=models.CASCADE,
                             related_name='logs', verbose_name='добавка')
    date = models.DateField(verbose_name='день')
    status = models.CharField(max_length=7, choices=Status.choices,
                              verbose_name='отметка')
    at = models.DateTimeField(auto_now=True, verbose_name='когда отмечено')

    class Meta:
        ordering = ['-date']
        verbose_name = 'Отметка приёма'
        verbose_name_plural = 'Отметки приёма'
        constraints = [models.UniqueConstraint(
            fields=['item', 'date'], name='unique_supplement_log')]

    def __str__(self):
        return f'{self.item} {self.date}: {self.get_status_display()}'
