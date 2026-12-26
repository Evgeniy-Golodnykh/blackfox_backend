from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Custom User model."""

    class Gender(models.TextChoices):
        FEMALE = 'female'
        MALE = 'male'

    class Roles(models.TextChoices):
        ADMIN = 'admin'
        COACH = 'coach'
        USER = 'user'

    email = models.EmailField(
        max_length=254,
        unique=True,
        verbose_name='email',
    )
    image = models.ImageField(
        upload_to='user_images/',
        verbose_name='изображение',
        blank=True,
        null=True,
    )
    gender = models.CharField(
        max_length=6,
        choices=Gender.choices,
        default=None,
        verbose_name='пол',
    )
    role = models.CharField(
        max_length=5,
        choices=Roles.choices,
        default=Roles.USER,
        verbose_name='роль',
    )
    fatsecret_token = models.CharField(
        max_length=100,
        verbose_name='fatsecret_token',
        blank=True,
        null=True,
    )
    fatsecret_secret = models.CharField(
        max_length=100,
        verbose_name='fatsecret_secret',
        blank=True,
        null=True,
    )
    pd_consent_at = models.DateTimeField(
        verbose_name='согласие на обработку ПДн',
        help_text='Когда дал согласие при регистрации (152-ФЗ). Пусто — '
                  'аккаунт создан раньше, чем появилось согласие.',
        blank=True,
        null=True,
    )
    # The account works right away; the e-mail is confirmed later by the
    # link in the letter. Blocking is is_active, not this.
    email_confirmed = models.BooleanField(
        default=False,
        verbose_name='почта подтверждена',
    )

    # One person's second account: a client who is a coach too gets a
    # coach account tied to their own. They sign in with the client
    # account's e-mail and password and switch with one tap; the bot
    # writes to both in the same Telegram.
    owner = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='linked_accounts',
        verbose_name='основной аккаунт',
    )

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['username']

    class Meta:
        verbose_name = 'User'
        verbose_name_plural = 'Users'
        ordering = ['email']

    @property
    def is_admin(self):
        return self.role == self.Roles.ADMIN or self.is_superuser

    @property
    def is_coach(self):
        return self.role == self.Roles.COACH

    @property
    def is_female(self):
        return self.gender == self.Gender.FEMALE


class CoachProfile(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        verbose_name='профиль тренера',
        related_name='coach_profile'
    )
    specialization = models.JSONField(default=list, blank=True)
    experience_years = models.PositiveIntegerField(default=0)
    education = models.JSONField(default=list, blank=True)
    bio = models.TextField(blank=True)
    price = models.CharField(max_length=100, blank=True)
    instagram = models.CharField(max_length=100, blank=True)
    telegram = models.CharField(max_length=100, blank=True)

    def __str__(self):
        return f'Профиль тренера: {self.user.get_full_name()}'


class MilestoneEvent(models.Model):
    """Things a medal counts that nothing else keeps: a «Знание дня» read,
    a library video opened, a share picture made. One a key — reading the
    same fact twice counts once."""

    class Kind(models.TextChoices):
        TIP = 'tip', 'знание дня'
        VIDEO = 'video', 'видео лектория'
        SHARE = 'share', 'карточка'

    user = models.ForeignKey(User, on_delete=models.CASCADE,
                             related_name='milestone_events')
    kind = models.CharField(max_length=8, choices=Kind.choices)
    key = models.CharField(max_length=80)
    date = models.DateField()

    class Meta:
        verbose_name = 'событие для достижений'
        verbose_name_plural = 'события для достижений'
        constraints = [models.UniqueConstraint(
            fields=('user', 'kind', 'key'), name='milestone_event_once')]


class CardLayout(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    screen = models.CharField(max_length=16)
    cards = models.JSONField(default=list)

    class Meta:
        unique_together = ('user', 'screen')
