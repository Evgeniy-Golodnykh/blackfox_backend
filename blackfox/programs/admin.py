from django.contrib import admin

from programs.models import (
    CoachExercise, LiftMax, OwnWorkout, PersonalProgram, ProgramDay,
    ProgramEnrollment, ProgramInfo, ProgramLabel, ProgramPhoto, ProgramPrice,
    ProgramSchedule, TrainingProgram, WorkoutComment, WorkoutLog,
)


class ProgramDayInline(admin.StackedInline):
    model = ProgramDay
    extra = 1
    ordering = ('day',)


@admin.register(TrainingProgram)
class TrainingProgramAdmin(admin.ModelAdmin):
    list_display = ('title', 'slug', 'is_published', 'days_count')
    list_editable = ('is_published',)
    inlines = (ProgramDayInline,)

    @admin.display(description='тренировок')
    def days_count(self, obj):
        return obj.days.count()


@admin.register(ProgramDay)
class ProgramDayAdmin(admin.ModelAdmin):
    list_display = ('program', 'day', 'title')
    list_filter = ('program',)
    ordering = ('program', 'day')


@admin.register(ProgramEnrollment)
class ProgramEnrollmentAdmin(admin.ModelAdmin):
    list_display = ('user', 'program', 'started_on', 'paid_until')
    list_filter = ('program',)
    list_editable = ('paid_until',)
    raw_id_fields = ('user',)


@admin.register(WorkoutLog)
class WorkoutLogAdmin(admin.ModelAdmin):
    list_display = ('user', 'day', 'level', 'done_on', 'feel')
    list_filter = ('day__program',)
    raw_id_fields = ('user',)


@admin.register(ProgramPrice)
class ProgramPriceAdmin(admin.ModelAdmin):
    list_display = ('program', 'rubles', 'updated_at')


@admin.register(ProgramSchedule)
class ProgramScheduleAdmin(admin.ModelAdmin):
    list_display = ('program', 'mode', 'starts_on', 'gap_alerted_on')


@admin.register(ProgramInfo)
class ProgramInfoAdmin(admin.ModelAdmin):
    list_display = ('program', 'sport', 'kind', 'weeks')
    list_filter = ('sport', 'kind')


@admin.register(ProgramLabel)
class ProgramLabelAdmin(admin.ModelAdmin):
    list_display = ('program', 'text')


@admin.register(ProgramPhoto)
class ProgramPhotoAdmin(admin.ModelAdmin):
    list_display = ('program', 'image')


@admin.register(PersonalProgram)
class PersonalProgramAdmin(admin.ModelAdmin):
    list_display = ('program', 'client', 'coach', 'opens', 'status')
    list_filter = ('status', 'opens')
    raw_id_fields = ('program', 'client', 'coach')


@admin.register(WorkoutComment)
class WorkoutCommentAdmin(admin.ModelAdmin):
    list_display = ('day', 'author', 'created_at', 'read_at')
    raw_id_fields = ('day', 'author')


@admin.register(OwnWorkout)
class OwnWorkoutAdmin(admin.ModelAdmin):
    list_display = ('user', 'done_on', 'kind', 'title', 'minutes')
    list_filter = ('kind',)
    search_fields = ('user__username', 'user__email', 'title')
    date_hierarchy = 'done_on'
    raw_id_fields = ('user',)


@admin.register(CoachExercise)
class CoachExerciseAdmin(admin.ModelAdmin):
    list_display = ('name', 'owner', 'video', 'updated_at')
    search_fields = ('name', 'owner__email')
    raw_id_fields = ('owner',)


@admin.register(LiftMax)
class LiftMaxAdmin(admin.ModelAdmin):
    list_display = ('user', 'name', 'weight', 'reps', 'done_on')
    search_fields = ('user__username', 'user__email', 'name')
    raw_id_fields = ('user',)
