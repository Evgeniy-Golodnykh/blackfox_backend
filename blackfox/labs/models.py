from django.conf import settings
from django.db import models


class LabReport(models.Model):
    """One lab form: the day blood was taken and the lab. The file itself
    is never kept — only the numbers the client checked and saved."""

    class Source(models.TextChoices):
        PDF = 'pdf', 'PDF'
        PHOTO = 'photo', 'Фото или скан'

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='lab_reports')
    taken = models.DateField(verbose_name='дата сдачи')
    lab = models.CharField(max_length=60, blank=True,
                           verbose_name='лаборатория')
    source = models.CharField(max_length=5, choices=Source.choices,
                              default=Source.PDF)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-taken', '-id')
        verbose_name = 'Анализ'
        verbose_name_plural = 'Анализы'

    def __str__(self):
        return f'{self.user} · {self.lab or "анализ"} · {self.taken}'


class LabResult(models.Model):
    """One marker of a form, in the unit checked by the client; the
    norm is the lab's, as printed."""

    report = models.ForeignKey(LabReport, on_delete=models.CASCADE,
                               related_name='results')
    key = models.CharField(max_length=60, db_index=True,
                           verbose_name='показатель')
    name = models.CharField(max_length=120, verbose_name='как в бланке')
    value = models.FloatField()
    sign = models.CharField(max_length=1, blank=True, default='')
    unit = models.CharField(max_length=30, blank=True)
    ref_low = models.FloatField(null=True, blank=True)
    ref_high = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ('id',)
        verbose_name = 'Показатель'
        verbose_name_plural = 'Показатели'

    def __str__(self):
        return f'{self.name} {self.value} {self.unit}'


class LabNudge(models.Model):
    """A card about «Анализы» on the client's «Сегодня»: a coach's ask, or
    one of our own reminders — when it was shown and when closed."""

    class Kind(models.TextChoices):
        INTRO = 'intro', 'Знание дня'
        COACH = 'coach', 'Просьба тренера'
        RETEST = 'retest', 'Пора пересдать'
        FOX = 'fox', 'Фокс подсказывает'

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='lab_nudges')
    kind = models.CharField(max_length=6, choices=Kind.choices)
    coach = models.ForeignKey(settings.AUTH_USER_MODEL, null=True,
                              blank=True, on_delete=models.SET_NULL,
                              related_name='+')
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('-created_at',)
        verbose_name = 'Напоминание об анализах'
        verbose_name_plural = 'Напоминания об анализах'
