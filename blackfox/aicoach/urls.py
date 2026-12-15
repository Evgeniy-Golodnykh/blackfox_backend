from django.urls import path

from aicoach.views import (
    BlackView, FeedbackView, HandoffView, MemoryFactView, MemoryView,
    DayEffortView, MessagesView, PlanView, ProgramFormatView, SummaryView,
)

urlpatterns = [
    path('ai/', BlackView.as_view(), name='ai'),
    path('admin/programs/<slug:slug>/import/format/',
         ProgramFormatView.as_view(), name='admin-program-format'),
    path('admin/programs/<slug:slug>/estimate/',
         DayEffortView.as_view(), name='admin-program-estimate'),
    path('ai/messages/', MessagesView.as_view(), name='ai-messages'),
    path('ai/messages/<int:pk>/feedback/', FeedbackView.as_view(),
         name='ai-feedback'),
    path('ai/messages/<int:pk>/handoff/', HandoffView.as_view(),
         name='ai-handoff'),
    path('ai/plan/', PlanView.as_view(), name='ai-plan'),
    path('ai/memory/', MemoryView.as_view(), name='ai-memory'),
    path('ai/memory/summary/', SummaryView.as_view(),
         name='ai-memory-summary'),
    path('ai/memory/<int:pk>/', MemoryFactView.as_view(),
         name='ai-memory-fact'),
]
