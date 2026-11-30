from django.urls import path

from programs.admin_api import (
    AdminAccessView, AdminAuthorsView, AdminClientDiaryView,
    AdminClientsView, AdminDayView, AdminDaysView, AdminImportView,
    AdminProgramsView, AdminProgramView, ReviewView, StaffParticipantsView,
    StaffProgramsView,
)
from programs.views import (
    DiaryView, MyProgramsView, ProgramCatalogView, ProgramDayView,
    ProgramView, StartProgramView,
)

urlpatterns = [
    path('admin/programs/', AdminProgramsView.as_view(),
         name='admin-programs'),
    path('admin/programs/<slug:slug>/', AdminProgramView.as_view(),
         name='admin-program'),
    path('admin/programs/<slug:slug>/days/', AdminDaysView.as_view(),
         name='admin-program-days'),
    path('admin/programs/<slug:slug>/days/<int:day>/',
         AdminDayView.as_view(), name='admin-program-day'),
    path('admin/programs/<slug:slug>/import/', AdminImportView.as_view(),
         name='admin-program-import'),
    path('admin/programs/<slug:slug>/clients/', AdminClientsView.as_view(),
         name='admin-program-clients'),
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
    path('programs/', MyProgramsView.as_view(), name='programs'),
    path('programs/catalog/', ProgramCatalogView.as_view(),
         name='programs-catalog'),
    path('programs/<slug:slug>/', ProgramView.as_view(), name='program'),
    path('programs/<slug:slug>/start/', StartProgramView.as_view(),
         name='program-start'),
    path('programs/<slug:slug>/diary/', DiaryView.as_view(),
         name='program-diary'),
    path('programs/<slug:slug>/days/<int:day>/', ProgramDayView.as_view(),
         name='program-day'),
]
