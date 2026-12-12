from django.contrib import admin

from aicoach.models import AiHandoff, AiMemory, AiMessage, AiUsage


@admin.register(AiMessage)
class AiMessageAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'text', 'feedback', 'created_at')
    list_filter = ('role', 'feedback')
    search_fields = ('user__username', 'user__email')


@admin.register(AiMemory)
class AiMemoryAdmin(admin.ModelAdmin):
    list_display = ('user', 'text', 'source', 'created_at')


@admin.register(AiHandoff)
class AiHandoffAdmin(admin.ModelAdmin):
    list_display = ('user', 'coach', 'text', 'created_at', 'seen_at')


@admin.register(AiUsage)
class AiUsageAdmin(admin.ModelAdmin):
    list_display = ('user', 'kind', 'model', 'tokens_in', 'tokens_out',
                    'cost_usd', 'created_at')
    list_filter = ('kind', 'model')
    search_fields = ('user__username', 'user__email')
