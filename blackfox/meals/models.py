"""«Еда по фото»: the dishes a client adds in the app.

With FatSecret linked a dish from its base goes into the FatSecret diary
and comes back with the usual sync; a dish FatSecret can't hold (a barcode,
a label, the client's own) stays here and is added to the day on top. Without
FatSecret the day's totals are summed from here."""

from django.conf import settings
from django.db import models


class Meal(models.TextChoices):
    BREAKFAST = 'breakfast', 'Завтрак'
    LUNCH = 'lunch', 'Обед'
    DINNER = 'dinner', 'Ужин'
    OTHER = 'other', 'Перекус'


class FoodEntry(models.Model):
    class Source(models.TextChoices):
        PHOTO = 'photo', 'фото'
        TEXT = 'text', 'текст'
        BARCODE = 'barcode', 'штрихкод'
        LABEL = 'label', 'этикетка'
        SEARCH = 'search', 'поиск'
        REPEAT = 'repeat', 'повтор'

    class Base(models.TextChoices):
        FATSECRET = 'fatsecret', 'FatSecret'
        OFF = 'off', 'Open Food Facts'
        OWN = 'own', 'своё блюдо'
        LABEL = 'label', 'этикетка'
        EXTRA = 'extra', 'добавка'

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='food_entries')
    date = models.DateField(db_index=True)
    meal = models.CharField(max_length=10, choices=Meal.choices)
    name = models.CharField(max_length=120)
    grams = models.FloatField()
    kcal = models.FloatField()
    protein = models.FloatField(default=0)
    fat = models.FloatField(default=0)
    carbs = models.FloatField(default=0)
    fiber = models.FloatField(default=0)
    sugar = models.FloatField(default=0)
    source = models.CharField(max_length=10, choices=Source.choices)
    base = models.CharField(max_length=10, choices=Base.choices)
    base_id = models.CharField(max_length=40, blank=True)
    # Set once the dish is in the client's FatSecret diary.
    fatsecret_entry_id = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('date', 'created_at', 'id')
        verbose_name = 'блюдо'
        verbose_name_plural = 'блюда'

    def __str__(self):
        return f'{self.name}, {self.grams:g} г'

    @property
    def in_fatsecret(self):
        return bool(self.fatsecret_entry_id)


class OwnFood(models.Model):
    """A dish the client typed in: name and per 100 g."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL,
                             on_delete=models.CASCADE,
                             related_name='own_foods')
    name = models.CharField(max_length=120)
    kcal = models.FloatField()
    protein = models.FloatField(default=0)
    fat = models.FloatField(default=0)
    carbs = models.FloatField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)
        constraints = [models.UniqueConstraint(fields=('user', 'name'),
                                               name='own_food_unique_name')]
        verbose_name = 'своё блюдо'
        verbose_name_plural = 'свои блюда'

    def __str__(self):
        return self.name


class PackagedProduct(models.Model):
    """A package is private until explicitly reviewed."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL,
                              on_delete=models.CASCADE)
    barcode = models.CharField(max_length=14, db_index=True)
    name = models.CharField(max_length=120)
    source = models.CharField(max_length=10)
    per100 = models.JSONField()
    pack_grams = models.FloatField(null=True, blank=True)
    verified = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('owner', 'barcode'),
                                    name='owner_product_code'),
            models.UniqueConstraint(fields=('barcode',),
                                    condition=models.Q(verified=True),
                                    name='verified_product_code'),
        ]
        verbose_name = 'продукт по штрихкоду'
        verbose_name_plural = 'продукты по штрихкоду'

    def __str__(self):
        return f'{self.name} · {self.barcode}'


class DiaryProduct(models.Model):
    """Private FatSecret references, separate from reviewed GTINs."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL,
                              on_delete=models.CASCADE)
    food_id = models.CharField(max_length=32)
    serving_id = models.CharField(max_length=32)
    first_seen = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('owner', 'food_id', 'serving_id'),
                                    name='owner_fs_product_serving'),
        ]
