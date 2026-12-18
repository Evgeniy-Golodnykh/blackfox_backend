from django.contrib import admin

from meals.models import FoodEntry, OwnFood


@admin.register(FoodEntry)
class FoodEntryAdmin(admin.ModelAdmin):
    list_display = ('user', 'date', 'meal', 'name', 'grams', 'kcal',
                    'source', 'base')
    list_filter = ('source', 'base', 'meal')
    raw_id_fields = ('user',)


@admin.register(OwnFood)
class OwnFoodAdmin(admin.ModelAdmin):
    list_display = ('user', 'name', 'kcal')
    raw_id_fields = ('user',)
