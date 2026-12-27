from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

SCORE = [MinValueValidator(1), MaxValueValidator(5)]


class DailyCheckin(models.Model):
    """The client's morning check-in: four 1–5 scores and maybe a weight."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='checkins',
        verbose_name='клиент',
    )
    date = models.DateField(verbose_name='день', db_index=True)
    weight = models.DecimalField(
        max_digits=5,
        decimal_places=1,
        null=True,
        blank=True,
        validators=[MinValueValidator(30), MaxValueValidator(300)],
        verbose_name='вес, кг',
    )
    sleep = models.PositiveSmallIntegerField(validators=SCORE,
                                             verbose_name='сон')
    wellbeing = models.PositiveSmallIntegerField(validators=SCORE,
                                                 verbose_name='бодрость')
    stress = models.PositiveSmallIntegerField(validators=SCORE,
                                              verbose_name='стресс')
    hunger = models.PositiveSmallIntegerField(validators=SCORE,
                                              verbose_name='голод')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Чек-ин'
        verbose_name_plural = 'Чек-ины'
        ordering = ['-date']
        constraints = [
            models.UniqueConstraint(fields=('user', 'date'),
                                    name='unique_daily_checkin'),
        ]

    def __str__(self):
        return f'Чек-ин {self.user} за {self.date}'


def progress_photo_path(_photo, _filename):
    """A random name under media/progress/: never guessable, and nginx
    doesn't serve the folder (infra/nginx) — the API hands photos out."""

    import uuid

    return f'progress/{uuid.uuid4().hex}.jpg'


class ProgressPhoto(models.Model):
    """«Фото прогресса»: once a month, front, side and back. Only the client
    and their coach see them."""

    class Pose(models.TextChoices):
        FRONT = 'front', 'Анфас'
        SIDE = 'side', 'Профиль'
        BACK = 'back', 'Спина'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='progress_photos',
        verbose_name='клиент',
    )
    month = models.DateField(verbose_name='месяц (1-е число)')
    pose = models.CharField(max_length=5, choices=Pose.choices,
                            verbose_name='поза')
    image = models.FileField(upload_to=progress_photo_path,
                             verbose_name='фото')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Фото прогресса'
        verbose_name_plural = 'Фото прогресса'
        ordering = ['-month', 'pose']
        constraints = [
            models.UniqueConstraint(fields=('user', 'month', 'pose'),
                                    name='unique_progress_photo'),
        ]

    def __str__(self):
        return f'{self.user} · {self.month:%m.%Y} · {self.get_pose_display()}'


class WhoopNight(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    sleep_id = models.CharField(max_length=128)
    details = models.JSONField(default=dict, blank=True)
    wake = models.DateTimeField()
    minutes = models.PositiveSmallIntegerField(null=True)
    recovery = models.FloatField(null=True)
    hrv = models.FloatField(null=True)
    resting = models.FloatField(null=True)
    synced = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('user', 'sleep_id'),
                                    name='unique_whoop_sleep'),
        ]
        indexes = [models.Index(fields=['user', 'wake'])]


class WeighIn(models.Model):
    """Standalone weight until a full check-in is saved for this date."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    date = models.DateField()
    weight = models.DecimalField(max_digits=5, decimal_places=1,
                                 validators=[MinValueValidator(30),
                                             MaxValueValidator(300)])

    class Meta:
        ordering = ['-date']
        constraints = [
            models.UniqueConstraint(
                fields=('user', 'date'), name='unique_weigh_in_day')
        ]
