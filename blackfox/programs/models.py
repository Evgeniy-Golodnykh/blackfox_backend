"""Training programs sold in the app's shop: one program per direction,
a workout per training day with an easy, a base and a hard version, and
the client's diary. The plan opens day by day: day N on the N-th calendar
day from the start — the first week free, the rest while access is paid.
"""

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class TrainingProgram(models.Model):
    is_group = models.BooleanField(default=False)
    slug = models.SlugField(
        max_length=40, unique=True, verbose_name='код',
        help_text='Тот же, что у программы в магазине приложения '
                  '(hyrox, crossfit, running, functional).')
    title = models.CharField(max_length=120, verbose_name='название')
    is_published = models.BooleanField(
        default=False, verbose_name='открыта',
        help_text='Пока не отмечено, программу нельзя начать.')

    class Meta:
        ordering = ['id']
        verbose_name = 'Программа'
        verbose_name_plural = 'Программы'

    def __str__(self):
        return self.title


TEXT_HELP = ('Абзацы — через пустую строку; строка с «• » — пункт '
             'списка; строка с «## » — подзаголовок.')


class ProgramDay(models.Model):
    """A training day. Calendar days without one are rest days."""

    program = models.ForeignKey(TrainingProgram, on_delete=models.CASCADE,
                                related_name='days',
                                verbose_name='программа')
    day = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1)], verbose_name='день',
        help_text='День от начала программы: 1, 2, 3… Дни без тренировки '
                  '— отдых.')
    title = models.CharField(max_length=120, verbose_name='тема дня')
    base = models.TextField(verbose_name='базовый вариант',
                            help_text=TEXT_HELP)
    easy = models.TextField(blank=True, default='',
                            verbose_name='лёгкий вариант',
                            help_text='Пусто — как базовый.')
    hard = models.TextField(blank=True, default='',
                            verbose_name='сложный вариант',
                            help_text='Пусто — как базовый.')
    effort = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        verbose_name='тяжесть (1–10)',
        help_text='Как тяжело задумано: 1 — прогулка, 10 — на пределе.')
    minutes = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(5), MaxValueValidator(600)],
        verbose_name='минут', help_text='Примерно, вся тренировка.')

    class Meta:
        ordering = ['program', 'day']
        verbose_name = 'Тренировка'
        verbose_name_plural = 'Тренировки'
        constraints = [models.UniqueConstraint(
            fields=['program', 'day'], name='unique_program_day')]

    def __str__(self):
        return f'{self.program} · день {self.day}: {self.title}'


class ProgramEnrollment(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='program_enrollments',
                             verbose_name='клиент')
    program = models.ForeignKey(TrainingProgram, on_delete=models.CASCADE,
                                related_name='enrollments',
                                verbose_name='программа')
    started_on = models.DateField(verbose_name='начало')
    paid_until = models.DateField(
        null=True, blank=True, verbose_name='оплачено до',
        help_text='Включительно. Пусто — только бесплатная неделя.')
    access_from = models.DateField(
        null=True, blank=True, verbose_name='доступ с',
        help_text='С этой даты клиенту видны дни программы, и прошедшие '
                  'до его старта. Пусто — с его старта.')
    left_on = models.DateField(
        null=True, blank=True, verbose_name='вышел из программы',
        help_text='Клиент вышел сам: программы нет в его календаре, бот о '
                  'ней не пишет. Дневник и оплата остаются — вернуться '
                  'можно в любой момент, без новой бесплатной недели.')

    class Meta:
        verbose_name = 'Участник программы'
        verbose_name_plural = 'Участники программ'
        constraints = [models.UniqueConstraint(
            fields=['user', 'program'], name='unique_program_enrollment')]

    def __str__(self):
        return f'{self.user} · {self.program} с {self.started_on:%d.%m.%Y}'


class WorkoutSkip(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    day = models.ForeignKey(ProgramDay, on_delete=models.CASCADE)
    reason = models.CharField(max_length=160)

    class Meta:
        unique_together = ('user', 'day')


class WorkoutLog(models.Model):
    """The diary: one entry per training day."""

    actual_minutes = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(1440)])

    exercises = models.JSONField(default=list, blank=True)

    class Level(models.TextChoices):
        EASY = 'easy', 'лёгкий'
        BASE = 'base', 'базовый'
        HARD = 'hard', 'сложный'

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='workout_logs',
                             verbose_name='клиент')
    day = models.ForeignKey(ProgramDay, on_delete=models.CASCADE,
                            related_name='logs', verbose_name='тренировка')
    level = models.CharField(max_length=4, choices=Level.choices,
                             default=Level.BASE, verbose_name='вариант')
    done_on = models.DateField(verbose_name='дата')
    result = models.CharField(max_length=300, blank=True, default='',
                              verbose_name='результат',
                              help_text='Веса, время, раунды.')
    feel = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        verbose_name='самочувствие (1–5)')
    note = models.TextField(blank=True, default='', max_length=2000,
                            verbose_name='заметка')
    effort = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        verbose_name='насколько тяжело (1–10)',
        help_text='Ответ клиента после тренировки.')
    updated_at = models.DateTimeField(auto_now=True,
                                      verbose_name='изменено')

    class Meta:
        ordering = ['-done_on', '-id']
        verbose_name = 'Запись дневника'
        verbose_name_plural = 'Дневник тренировок'
        constraints = [models.UniqueConstraint(
            fields=['user', 'day'], name='unique_workout_log')]

    def __str__(self):
        return f'{self.user} · {self.day}'


class ProgramPrice(models.Model):
    """What 30 days of a program cost, set by the admin in the app (a
    table of its own, so the programs table stays as it is)."""

    program = models.OneToOneField(TrainingProgram,
                                   on_delete=models.CASCADE,
                                   related_name='price',
                                   verbose_name='программа')
    rubles = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='цена за 30 дней, ₽',
        help_text='Пусто — «Цена скоро».')
    updated_at = models.DateTimeField(auto_now=True,
                                      verbose_name='изменено')

    class Meta:
        verbose_name = 'Цена программы'
        verbose_name_plural = 'Цены программ'

    def __str__(self):
        return f'{self.program}: {self.rubles or "—"} ₽'


class ProgramSchedule(models.Model):
    """How a program runs (a table of its own, so the programs table stays
    as it is). «calendar» — one stream for everyone: day 1 is `starts_on`,
    today's workout is the same for all, a client joins at today's day.
    «personal» — each client starts at day 1 on the day they start."""

    class Mode(models.TextChoices):
        CALENDAR = 'calendar', 'сквозная (по календарю)'
        PERSONAL = 'personal', 'с первого дня'

    program = models.OneToOneField(TrainingProgram,
                                   on_delete=models.CASCADE,
                                   related_name='schedule',
                                   verbose_name='программа')
    mode = models.CharField(max_length=8, choices=Mode.choices,
                            default=Mode.CALENDAR, verbose_name='режим')
    starts_on = models.DateField(
        null=True, blank=True, verbose_name='день 1',
        help_text='Для сквозной программы: дата первого дня.')
    gap_alerted_on = models.DateField(
        null=True, blank=True, verbose_name='предупреждали о конце',
        help_text='Когда последний раз писали, что тренировки '
                  'заканчиваются.')

    class Meta:
        verbose_name = 'Расписание программы'
        verbose_name_plural = 'Расписания программ'

    def __str__(self):
        return f'{self.program}: {self.get_mode_display()}'


class ProgramInfo(models.Model):
    """What the shop shows of a program written in the app (a table of
    its own, so the programs table stays as it is). «subscription» — runs
    on and on while paid for; «once» — a plan of a fixed length bought
    once (e.g. 12 weeks to a 10 km race): the client picks the start date,
    day 1 falls on it."""

    class Kind(models.TextChoices):
        SUBSCRIPTION = 'subscription', 'по подписке'
        ONCE = 'once', 'разовая'

    class Sport(models.TextChoices):
        HYROX = 'hyrox', 'Hyrox'
        CROSSFIT = 'crossfit', 'CrossFit'
        RUNNING = 'running', 'Running'
        FUNCTIONAL = 'functional', 'Functional Fitness'

    program = models.OneToOneField(TrainingProgram,
                                   on_delete=models.CASCADE,
                                   related_name='info',
                                   verbose_name='программа')
    sport = models.CharField(max_length=20, choices=Sport.choices,
                             verbose_name='направление')
    kind = models.CharField(max_length=12, choices=Kind.choices,
                            default=Kind.ONCE, verbose_name='тип')
    summary = models.CharField(max_length=300, blank=True, default='',
                               verbose_name='коротко о программе')
    weeks = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(52)],
        verbose_name='недель', help_text='Для разовой программы.')
    days_per_week = models.PositiveSmallIntegerField(
        default=4, validators=[MinValueValidator(1), MaxValueValidator(7)],
        verbose_name='тренировок в неделю')
    minutes = models.PositiveSmallIntegerField(
        default=60, validators=[MinValueValidator(10),
                                MaxValueValidator(300)],
        verbose_name='минут на тренировку')

    class Meta:
        ordering = ['id']
        verbose_name = 'Описание программы'
        verbose_name_plural = 'Описания программ'

    def __str__(self):
        return f'{self.program}: {self.get_kind_display()}'


class ProgramAuthor(models.Model):
    """A coach who leads a program: fills in its workouts, opens it,
    manages its participants. Given and taken by the admin (a table of
    its own, so the programs table stays as it is)."""

    program = models.ForeignKey(TrainingProgram, on_delete=models.CASCADE,
                                related_name='authors',
                                verbose_name='программа')
    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='authored_programs',
                             verbose_name='тренер')
    added_at = models.DateTimeField(auto_now_add=True,
                                    verbose_name='добавлен')

    class Meta:
        ordering = ['added_at', 'id']
        verbose_name = 'Тренер программы'
        verbose_name_plural = 'Тренеры программ'
        constraints = [models.UniqueConstraint(
            fields=['program', 'user'], name='unique_program_author')]

    def __str__(self):
        return f'{self.program}: {self.user}'


class CoachDuties(models.Model):
    """What a coach does: leads clients' nutrition, programs, or both —
    set by the admin; it shapes the coach's menu in the app. No row — the
    nutrition coach (as before)."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL,
                                on_delete=models.CASCADE,
                                related_name='coach_duties',
                                verbose_name='тренер')
    nutrition = models.BooleanField(default=True, verbose_name='питание')
    programs = models.BooleanField(default=False, verbose_name='программы')

    class Meta:
        verbose_name = 'Что ведёт тренер'
        verbose_name_plural = 'Что ведут тренеры'

    def __str__(self):
        parts = [p for p, on in (('питание', self.nutrition),
                                 ('программы', self.programs)) if on]
        return f'{self.user}: {", ".join(parts) or "—"}'


class ProgramReview(models.Model):
    """A program a coach made: a draft until they send it for review, then
    the admin approves it (the coach may open it) or returns it with a
    comment. Programs the admin made have no row — approved (a table of
    its own, so the programs table stays as it is)."""

    class Status(models.TextChoices):
        DRAFT = 'draft', 'черновик'
        REVIEW = 'review', 'на проверке'
        RETURNED = 'returned', 'вернули на доработку'
        APPROVED = 'approved', 'одобрена'

    program = models.OneToOneField(TrainingProgram, on_delete=models.CASCADE,
                                   related_name='review',
                                   verbose_name='программа')
    status = models.CharField(max_length=8, choices=Status.choices,
                              default=Status.DRAFT, verbose_name='статус')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,
                                   on_delete=models.SET_NULL, null=True,
                                   related_name='+', verbose_name='создал')
    comment = models.TextField(blank=True, default='', max_length=1000,
                               verbose_name='комментарий администратора')
    proposed_price = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='предложенная цена, ₽')
    new_direction = models.CharField(
        max_length=120, blank=True, default='',
        verbose_name='предложено новое направление')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='изменено')

    class Meta:
        verbose_name = 'Проверка программы'
        verbose_name_plural = 'Проверка программ'

    def __str__(self):
        return f'{self.program}: {self.get_status_display()}'


class ProgramLabel(models.Model):
    """A short mark on the program's card — «PRO», «NEW». Set by the admin
    (a table of its own, so the programs table stays as it is)."""

    program = models.OneToOneField(TrainingProgram, on_delete=models.CASCADE,
                                   related_name='label',
                                   verbose_name='программа')
    text = models.CharField(max_length=12, verbose_name='метка')

    class Meta:
        verbose_name = 'Метка программы'
        verbose_name_plural = 'Метки программ'

    def __str__(self):
        return f'{self.program}: {self.text}'


class ProgramPhoto(models.Model):
    """The program's own photo on its card and page (none — the
    direction's picture from the app). A table of its own, so the programs
    table stays as it is."""

    program = models.OneToOneField(TrainingProgram, on_delete=models.CASCADE,
                                   related_name='photo',
                                   verbose_name='программа')
    image = models.ImageField(upload_to='programs/', verbose_name='фото')

    class Meta:
        verbose_name = 'Фото программы'
        verbose_name_plural = 'Фото программ'

    def __str__(self):
        return str(self.program)


class PersonalProgram(models.Model):
    """A coach's program for one client: written a week or two ahead,
    open to the client without paying, never on the shop's shelf. The
    program itself is an ordinary one (days, diary, editor); this row says
    whose it is and how it opens. Its day 1 is the client's `started_on`.
    A table of its own, so the programs table stays as it is."""

    class Opens(models.TextChoices):
        DAY = 'day', 'день в день'
        WEEK = 'week', 'сразу неделю'

    class Status(models.TextChoices):
        ACTIVE = 'active', 'идёт'
        PAUSED = 'paused', 'на паузе'
        CLOSED = 'closed', 'доступ закрыт'

    program = models.OneToOneField(TrainingProgram, on_delete=models.CASCADE,
                                   related_name='personal',
                                   verbose_name='программа')
    client = models.ForeignKey(settings.AUTH_USER_MODEL,
                               on_delete=models.CASCADE,
                               related_name='personal_programs',
                               verbose_name='клиент')
    coach = models.ForeignKey(settings.AUTH_USER_MODEL,
                              on_delete=models.CASCADE,
                              related_name='personal_programs_led',
                              verbose_name='тренер')
    opens = models.CharField(
        max_length=4, choices=Opens.choices, default=Opens.DAY,
        verbose_name='открывается',
        help_text='День в день — каждая тренировка в свой день; сразу '
                  'неделю — вся текущая неделя (пн–вс).')
    status = models.CharField(max_length=6, choices=Status.choices,
                              default=Status.ACTIVE, verbose_name='статус')
    access_until = models.DateField(null=True, blank=True)
    reminder_days = models.PositiveSmallIntegerField(null=True, blank=True)
    auto_close = models.BooleanField(default=True)
    reminded_until = models.DateField(null=True, editable=False)

    def expired(self, today):
        return bool(self.auto_close and self.access_until
                    and today > self.access_until)

    def term(self):
        return {'access_until': self.access_until,
                'reminder_days': self.reminder_days,
                'auto_close': self.auto_close}

    paused_on = models.DateField(
        null=True, blank=True, verbose_name='на паузе с',
        help_text='С этого дня новые тренировки не открываются.')
    created_at = models.DateTimeField(auto_now_add=True,
                                      verbose_name='создана')

    class Meta:
        verbose_name = 'Персональная программа'
        verbose_name_plural = 'Персональные программы'
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(
            fields=['coach', 'client'], name='unique_personal_program')]

    def __str__(self):
        return f'{self.program} → {self.client}'


class WorkoutComment(models.Model):
    """The talk under one workout of a personal program: the client and
    the coach, in turn. `read_at` — when the other side opened it."""

    day = models.ForeignKey(ProgramDay, on_delete=models.CASCADE,
                            related_name='comments',
                            verbose_name='тренировка')
    message_id = models.CharField(max_length=64, blank=True, default='')
    thread = models.CharField(max_length=60, blank=True, default='')
    author = models.ForeignKey(settings.AUTH_USER_MODEL,
                               on_delete=models.CASCADE,
                               related_name='workout_comments',
                               verbose_name='автор')
    text = models.TextField(max_length=2000, verbose_name='текст')
    created_at = models.DateTimeField(auto_now_add=True,
                                      verbose_name='написан')
    read_at = models.DateTimeField(null=True, blank=True,
                                   verbose_name='прочитан')

    class Meta:
        verbose_name = 'Комментарий к тренировке'
        verbose_name_plural = 'Комментарии к тренировкам'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.day} · {self.author}'


class OwnWorkout(models.Model):
    """A workout the client did (or plans) on their own, beside the
    programs: a run, the gym, a match. It sits in the same training
    calendar as the programs' days."""

    exercises = models.JSONField(default=list, blank=True)

    class Kind(models.TextChoices):
        RUN = 'run', 'Бег'
        STRENGTH = 'strength', 'Силовая'
        FUNCTIONAL = 'functional', 'Функциональная'
        CROSSFIT = 'crossfit', 'CrossFit'
        HYROX = 'hyrox', 'HYROX'
        CARDIO = 'cardio', 'Кардио'
        BIKE = 'bike', 'Велосипед'
        SWIM = 'swim', 'Плавание'
        YOGA = 'yoga', 'Йога, растяжка'
        GAME = 'game', 'Игровой спорт'
        OTHER = 'other', 'Другое'

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='own_workouts',
                             verbose_name='клиент')
    done_on = models.DateField(verbose_name='дата')
    kind = models.CharField(max_length=10, choices=Kind.choices,
                            default=Kind.OTHER, verbose_name='вид')
    title = models.CharField(max_length=120, blank=True, default='',
                             verbose_name='название',
                             help_text='Пусто — по виду.')
    minutes = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(1440)],
        verbose_name='минут')
    result = models.CharField(max_length=300, blank=True, default='',
                              verbose_name='результат',
                              help_text='Км, веса, время, раунды.')
    feel = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        verbose_name='самочувствие (1–5)')
    note = models.TextField(blank=True, default='', max_length=2000,
                            verbose_name='заметка')
    effort = models.PositiveSmallIntegerField(
        null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        verbose_name='насколько тяжело (1–10)',
        help_text='Ответ клиента.')
    done = models.BooleanField(
        default=False, verbose_name='сделана',
        help_text='Запланированную клиент отмечает сам; прошедшая дата '
                  'при добавлении — сразу сделана.')
    created_at = models.DateTimeField(auto_now_add=True,
                                      verbose_name='добавлена')
    updated_at = models.DateTimeField(auto_now=True,
                                      verbose_name='изменена')

    operation = models.CharField(max_length=96, null=True, editable=False)

    class Meta:
        ordering = ['-done_on', '-id']
        constraints = [models.UniqueConstraint(
            fields=['user', 'operation'], name='own_operation_once')]
        verbose_name = 'Своя тренировка'
        verbose_name_plural = 'Свои тренировки'
        indexes = [models.Index(fields=['user', 'done_on'])]

    def __str__(self):
        return f'{self.user} · {self.done_on:%d.%m.%Y} · {self.label}'

    @property
    def label(self):
        return self.title or self.get_kind_display()


class CoachExercise(models.Model):
    """«Мои упражнения»: a coach's own exercise with its video, offered
    by its first letters in the workout constructor. Changing the video
    here changes it in every day of the coach's programs."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL,
                              on_delete=models.CASCADE,
                              related_name='exercises',
                              verbose_name='тренер')
    name = models.CharField(max_length=120, verbose_name='название')
    video = models.URLField(max_length=500, blank=True, default='',
                            verbose_name='видео')
    published_bfn = models.BooleanField(default=False)
    usual = models.CharField(max_length=80, blank=True, default='',
                             verbose_name='обычно',
                             help_text='Как его обычно пишут: «5 × 5 70%».')
    created_at = models.DateTimeField(auto_now_add=True,
                                      verbose_name='добавлено')
    updated_at = models.DateTimeField(auto_now=True,
                                      verbose_name='изменено')

    class Meta:
        verbose_name = 'Упражнение тренера'
        verbose_name_plural = 'Упражнения тренеров'
        ordering = ['name', 'id']
        # Case is checked in the API too («присед» = «Присед»).
        unique_together = ('owner', 'name')

    def __str__(self):
        return self.name


class LiftMax(models.Model):
    """«Мои максимумы»: a hard set the client remembers — weight × reps.
    The app turns it into an estimated one-rep maximum and shows kilos
    next to the percentages in a workout. Each new set is a row of its
    own, so the growth is kept; one row per exercise a day."""

    MAX_REPS = 15

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='lift_maxes',
                             verbose_name='клиент')
    exercise = models.CharField(
        max_length=120, verbose_name='упражнение (код)',
        help_text='Код известного упражнения или «own:название».')
    name = models.CharField(max_length=120, verbose_name='название')
    weight = models.DecimalField(
        max_digits=5, decimal_places=2,
        validators=[MinValueValidator(1), MaxValueValidator(600)],
        verbose_name='вес, кг')
    reps = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(MAX_REPS)],
        verbose_name='повторов')
    done_on = models.DateField(verbose_name='дата')

    class Meta:
        ordering = ['-done_on', '-id']
        verbose_name = 'Максимум в упражнении'
        verbose_name_plural = 'Максимумы в упражнениях'
        constraints = [models.UniqueConstraint(
            fields=['user', 'exercise', 'done_on'],
            name='unique_lift_max_a_day')]

    def __str__(self):
        return f'{self.user} · {self.name} · {self.weight} × {self.reps}'


class WorkoutTemplate(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE
    )
    title = models.CharField(max_length=120)
    kind = models.CharField(
        max_length=8, choices=[('day', 'День'), ('block', 'Блок')]
    )
    body = models.TextField(max_length=60000)

    class Meta:
        ordering = ['-id']
        constraints = [
            models.UniqueConstraint(
                fields=['owner', 'kind', 'title'],
                name='unique_coach_workout_template',
            )
        ]


class CatalogVideo(models.Model):
    key = models.CharField(max_length=160, primary_key=True)
    video = models.URLField(max_length=500)
    updated_at = models.DateTimeField(auto_now=True)


class VideoReport(models.Model):
    key = models.CharField(max_length=160, db_index=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    video = models.URLField(max_length=500)
    reason = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('key', 'author')


class Movement(models.Model):
    """Shared catalog. Negative ids keep the original mobile contract."""
    id = models.IntegerField(primary_key=True)
    key = models.SlugField(max_length=160, unique=True)
    name = models.CharField(max_length=120, unique=True)
    aliases = models.JSONField(default=list)
    video = models.URLField(max_length=500, blank=True)
    source = models.CharField(max_length=48, blank=True)
    equipment = models.JSONField(default=list)
    movement = models.CharField(max_length=64)
    muscles = models.JSONField(default=list)
    level = models.CharField(max_length=32, blank=True)
    search_text = models.TextField()
    tags = models.TextField()
    position = models.PositiveIntegerField(db_index=True)

    class Meta:
        ordering = ('position', 'id')
        constraints = [
            models.UniqueConstraint(
                fields=['video'], condition=~models.Q(video=''),
                name='unique_movement_video'),
        ]

    def as_item(self):
        return dict(id=self.pk, key=self.key, name=self.name,
                    aliases=self.aliases,
                    video=self.video, videoSource=self.source,
                    usual='', uses=0,
                    equipment=self.equipment, movement=self.movement,
                    muscles=self.muscles, level=self.level)


class TrainingPhase(models.Model):
    class Kind(models.TextChoices):
        BASE = 'base', 'База'
        VOLUME = 'volume', 'Набор объёма'
        INTENSITY = 'intensity', 'Интенсивность'
        DELOAD = 'deload', 'Разгрузка'
        PEAK = 'peak', 'Подводка'
        RACE = 'race', 'Соревнования'
        RECOVERY = 'recovery', 'Восстановление'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    start = models.DateField()
    kind = models.CharField(max_length=16, choices=Kind.choices)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name='+',
        on_delete=models.SET_NULL, null=True)

    class Meta:
        unique_together = ('user', 'start')


class SharedAdvice(models.Model):
    """One current snapshot per client and workout, shared across roles."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    slot = models.PositiveBigIntegerField(default=0)
    day = models.DateField()
    fingerprint = models.CharField(max_length=64)
    decision = models.JSONField(default=dict)
    started = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('user', 'slot')


class DeviceSession(models.Model):
    """Allowlisted workout summary, pending explicit diary reconciliation."""

    class Source(models.TextChoices):
        WHOOP = 'whoop', 'WHOOP'
        GARMIN = 'garmin', 'Garmin'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    source = models.CharField(max_length=8, choices=Source.choices)
    external_id = models.CharField(max_length=128)
    started = models.DateTimeField()
    ended = models.DateTimeField()
    kind = models.CharField(max_length=10, choices=OwnWorkout.Kind.choices)
    metrics = models.JSONField(default=dict, blank=True)
    own = models.ForeignKey(OwnWorkout, null=True, blank=True,
                            on_delete=models.SET_NULL)
    log = models.ForeignKey(WorkoutLog, null=True, blank=True,
                            on_delete=models.SET_NULL)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'source', 'external_id'],
                                    name='device_session_identity'),
            models.CheckConstraint(
                check=models.Q(ended__gt=models.F('started')),
                name='device_session_order'),
            models.CheckConstraint(
                check=models.Q(own__isnull=True) | models.Q(log__isnull=True),
                name='device_session_one_target'),
        ]
        indexes = [models.Index(fields=['user', 'started'])]


class WhoopLink(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL,
                                on_delete=models.CASCADE)
    member = models.BigIntegerField(unique=True, null=True)
    tokens = models.TextField(blank=True, editable=False)
    expires = models.DateTimeField(null=True)
    nonce = models.CharField(max_length=64, null=True, unique=True)
    deadline = models.DateTimeField(null=True)
    outcome = models.CharField(max_length=24, blank=True)


class CoachBatch(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    token = models.CharField(max_length=80)
    workout = models.JSONField()
    targets = models.JSONField()
    created = models.DateTimeField(auto_now_add=True)
    cancelled = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['owner', 'token'],
                                    name='coach_batch_request')
        ]


class ProgramDraft(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL,
                              on_delete=models.CASCADE)
    key = models.SlugField(max_length=64)
    revision = models.PositiveIntegerField(default=1)
    data = models.JSONField()
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('owner', 'key')


class WorkoutDraft(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL,
                              on_delete=models.CASCADE)
    day = models.ForeignKey(ProgramDay, on_delete=models.CASCADE)
    revision = models.PositiveIntegerField(default=0)
    data = models.JSONField(null=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('owner', 'day')


class DraftReceipt(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL,
                              on_delete=models.CASCADE)
    key = models.SlugField(max_length=64)
    revision = models.PositiveIntegerField()
    path = models.TextField()
    status = models.PositiveSmallIntegerField()
    result = models.JSONField()
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('owner', 'key')
