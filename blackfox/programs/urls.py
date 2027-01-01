from programs.workout_drafts import WorkoutDraftView
from django.urls import path

from programs.drafts import DraftsView, DraftView

from programs.previous import PreviousView
from programs.batch import BatchView, CancelBatchView
from programs.groups import GroupView, RosterView

from programs.admin_api import (
    AdminAccessView,
    AdminAuthorsView,
    AdminClientDiaryView,
    AdminClientsView,
    AdminDayView,
    AdminDaysView,
    AdminDeleteProgramView,
    AdminImportView,
    AdminPhotoView,
    AdminProgramsView,
    AdminProgramView,
    CandidatesView,
    ReviewView,
    StaffParticipantsView,
    StaffProgramsView,
)
from programs.exercises import (
    CopyDayView,
    CatalogVideoView,
    ExercisesView,
    ExerciseView,
    RecognizeView,
)
from programs.fox_result import ResultPreviewView
from programs.recovery import RecoveryView
from programs.load import LoadView, LoadWeekView, ProgramInsightsView
from programs.history import HistoryView
from programs.maxes import LiftMaxesView, LiftMaxView
from programs.own import OwnWorkoutsView, OwnWorkoutView
from programs.tables import table_view
from programs.templates_api import RemoveTemplateView, TemplatesView
from programs.personal import (
    CalendarView,
    FirstWeekView,
    PersonalProgramsView,
    PersonalProgramView,
    ShiftPersonalView,
    WorkoutCommentsView,
)
from programs.views import (
    DiaryView, LeaveProgramView, MyProgramsView, ProgramCatalogView,
    ProgramDayView, ProgramView, StartProgramView,
)

urlpatterns = [
    path('programs/<slug:slug>/days/<int:day>/draft/',
         WorkoutDraftView.as_view()),
    path('coach/drafts/', DraftsView.as_view()),
    path('coach/drafts/<slug:key>/', DraftView.as_view()),
    path('admin/programs/', AdminProgramsView.as_view(),
         name='admin-programs'),
    path('admin/programs/<slug:slug>/', AdminProgramView.as_view(),
         name='admin-program'),
    path('admin/programs/<slug:slug>/days/', AdminDaysView.as_view(),
         name='admin-program-days'),
    path('admin/programs/<slug:slug>/days/<int:day>/',
         AdminDayView.as_view(), name='admin-program-day'),
    path('admin/programs/<slug:slug>/import/table/',
         table_view().as_view(), name='admin-program-import-table'),
    path('admin/programs/<slug:slug>/import/', AdminImportView.as_view(),
         name='admin-program-import'),
    path('admin/programs/<slug:slug>/clients/', AdminClientsView.as_view(),
         name='admin-program-clients'),
    path('admin/programs/<slug:slug>/photo/', AdminPhotoView.as_view(),
         name='admin-program-photo'),
    path('admin/programs/<slug:slug>/delete/',
         AdminDeleteProgramView.as_view(), name='admin-program-delete'),
    path('admin/programs/<slug:slug>/candidates/', CandidatesView.as_view(),
         name='admin-program-candidates'),
    path('admin/programs/<slug:slug>/clients/<int:pk>/access/',
         AdminAccessView.as_view(), name='admin-program-access'),
    path('admin/programs/<slug:slug>/review/', ReviewView.as_view(),
         name='admin-program-review'),
    path('admin/programs/<slug:slug>/authors/', AdminAuthorsView.as_view(),
         name='admin-program-authors'),
    path('admin/programs/<slug:slug>/clients/<int:pk>/diary/',
         AdminClientDiaryView.as_view(), name='admin-program-client-diary'),
    path('staff/programs/', StaffProgramsView.as_view(),
         name='staff-programs'),
    path('staff/participants/', StaffParticipantsView.as_view(),
         name='staff-participants'),
    path('coach/groups/table/', table_view(draft=True).as_view()),
    path('coach/groups/', GroupView.as_view()),
    path('coach/groups/<slug:slug>/members/', RosterView.as_view()),
    path('coach/personal/first-week/', FirstWeekView.as_view()),
    path('coach/personal/', PersonalProgramsView.as_view(),
         name='personal-programs'),
    path('coach/personal/<slug:slug>/', PersonalProgramView.as_view(),
         name='personal-program'),
    path('coach/personal/<slug:slug>/calendar/', CalendarView.as_view()),
    path('coach/personal/<slug:slug>/shift/', ShiftPersonalView.as_view(),
         name='personal-program-shift'),
    path('programs/<slug:slug>/days/<int:day>/comments/',
         WorkoutCommentsView.as_view(), name='workout-comments'),
    path('admin/programs/<slug:slug>/days/<int:day>/copy/',
         CopyDayView.as_view(), name='admin-program-day-copy'),
    path('training/result-preview/', ResultPreviewView.as_view()),
    path('training/recovery/', RecoveryView.as_view()),
    path('training/previous/', PreviousView.as_view()),
    path('training/load/', LoadView.as_view(), name='training-load'),
    path('training/load/week/', LoadWeekView.as_view(),
         name='training-load-week'),
    path('admin/programs/<slug:slug>/insights/',
         ProgramInsightsView.as_view(), name='admin-program-insights'),
    path('coach/exercises/recognize/', RecognizeView.as_view()),
    path('coach/batches/', BatchView.as_view()),
    path('coach/batches/<int:pk>/cancel/', CancelBatchView.as_view()),
    path('coach/templates/', TemplatesView.as_view()),
    path('coach/templates/<int:pk>/', RemoveTemplateView.as_view()),
    path('coach/exercises/catalog/<slug:key>/', CatalogVideoView.as_view()),
    path('coach/exercises/', ExercisesView.as_view(), name='exercises'),
    path('coach/exercises/<int:pk>/', ExerciseView.as_view(),
         name='exercise'),
    path('training/history/', HistoryView.as_view(),
         name='training-history'),
    path('training/maxes/', LiftMaxesView.as_view(), name='lift-maxes'),
    path('training/maxes/<int:pk>/', LiftMaxView.as_view(),
         name='lift-max'),
    path('training/own/', OwnWorkoutsView.as_view(), name='own-workouts'),
    path('training/own/<int:pk>/', OwnWorkoutView.as_view(),
         name='own-workout'),
    path('programs/', MyProgramsView.as_view(), name='programs'),
    path('programs/catalog/', ProgramCatalogView.as_view(),
         name='programs-catalog'),
    path('programs/<slug:slug>/', ProgramView.as_view(), name='program'),
    path('programs/<slug:slug>/start/', StartProgramView.as_view(),
         name='program-start'),
    path('programs/<slug:slug>/leave/', LeaveProgramView.as_view(),
         name='program-leave'),
    path('programs/<slug:slug>/diary/', DiaryView.as_view(),
         name='program-diary'),
    path('programs/<slug:slug>/days/<int:day>/', ProgramDayView.as_view(),
         name='program-day'),
]
