from django.contrib import admin

from .models import LabNudge, LabReport


@admin.register(LabReport)
class LabReportAdmin(admin.ModelAdmin):
    # Health data: the admin sees that a form is there, not its numbers.
    list_display = ('user', 'lab', 'taken', 'source', 'created_at')
    fields = ('user', 'lab', 'taken', 'source')
    readonly_fields = fields


@admin.register(LabNudge)
class LabNudgeAdmin(admin.ModelAdmin):
    list_display = ('user', 'kind', 'created_at', 'dismissed_at', 'done_at')
