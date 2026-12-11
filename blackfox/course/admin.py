from django.contrib import admin

from course.models import ActionCheck, Enrollment, Lesson, LessonRead


@admin.register(Lesson)
class LessonAdmin(admin.ModelAdmin):
    list_display = ('day', 'title', 'check_action', 'is_published')
    list_editable = ('check_action', 'is_published')
    ordering = ('day',)


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ('user', 'started_on', 'bot_lessons')
    raw_id_fields = ('user',)


@admin.register(LessonRead)
class LessonReadAdmin(admin.ModelAdmin):
    list_display = ('user', 'lesson', 'read_at')
    raw_id_fields = ('user',)


@admin.register(ActionCheck)
class ActionCheckAdmin(admin.ModelAdmin):
    list_display = ('user', 'lesson', 'done', 'answered_at')
    list_filter = ('done',)
    raw_id_fields = ('user',)
