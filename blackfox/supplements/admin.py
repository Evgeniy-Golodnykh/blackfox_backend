from django.contrib import admin

from supplements.models import (
    SupplementItem, SupplementLog, SupplementSettings,
)


@admin.register(SupplementItem)
class SupplementItemAdmin(admin.ModelAdmin):
    list_display = ('user', 'name', 'dose', 'slot', 'state', 'recommended_by')
    list_filter = ('code', 'slot', 'state')
    raw_id_fields = ('user',)


@admin.register(SupplementLog)
class SupplementLogAdmin(admin.ModelAdmin):
    list_display = ('item', 'date', 'status', 'at')
    list_filter = ('status',)


@admin.register(SupplementSettings)
class SupplementSettingsAdmin(admin.ModelAdmin):
    list_display = ('user', 'morning', 'day', 'pre', 'evening', 'reminders')
    raw_id_fields = ('user',)
