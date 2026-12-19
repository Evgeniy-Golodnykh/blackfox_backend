from django import forms
from django.contrib import admin

from meals.models import FoodEntry, OwnFood, PackagedProduct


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


class PackageForm(forms.ModelForm):
    def clean_verified(self):
        value = self.cleaned_data['verified']
        other = PackagedProduct.objects.filter(
            barcode=self.instance.barcode, verified=True
        ).exclude(pk=self.instance.pk).first()
        if value and other:
            raise forms.ValidationError(
                f'Этот штрихкод уже подтверждён у «{other.name}» '
                f'(карточка №{other.pk}).')
        return value


@admin.register(PackagedProduct)
class PackagedProductAdmin(admin.ModelAdmin):
    form = PackageForm
    list_display = ('name', 'barcode', 'source', 'verified', 'updated_at')
    search_fields = ('barcode', 'name')
    list_filter = ('source', 'verified')
    raw_id_fields = ('owner',)
    readonly_fields = ('per100', 'source', 'barcode', 'owner')

    def has_add_permission(self, request):
        return False
