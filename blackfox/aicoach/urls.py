from aicoach.advice import AdviceView
from django.urls import path

from aicoach.agreements import AgreementsView
from aicoach.views import (
    AssistView, BlackView, DayEffortView, FeedbackView, FoodHintView,
    HandoffView, LinksView, MemoryFactView, MemoryView, MessagesView, PlanView,
    FirstWeekLoadView, FirstWeekFormatView, ProgramFormatView, SummaryView,
)

urlpatterns = [
    path("ai/advice/", AdviceView.as_view()),
    path("ai/advice/<str:username>/", AdviceView.as_view()),
    path('ai/agreements/', AgreementsView.as_view()),
    path('coach/personal/first-week/load/', FirstWeekLoadView.as_view()),
    path('coach/personal/first-week/format/', FirstWeekFormatView.as_view()),
    path('ai/', BlackView.as_view(), name='ai'),
    path('admin/programs/<slug:slug>/import/format/',
         ProgramFormatView.as_view(), name='admin-program-format'),
    path('admin/programs/<slug:slug>/estimate/',
         DayEffortView.as_view(), name='admin-program-estimate'),
    path('admin/programs/<slug:slug>/assist/', AssistView.as_view(),
         name='admin-program-assist'),
    path('ai/messages/', MessagesView.as_view(), name='ai-messages'),
    path('ai/messages/<int:pk>/feedback/', FeedbackView.as_view(),
         name='ai-feedback'),
    path('ai/messages/<int:pk>/handoff/', HandoffView.as_view(),
         name='ai-handoff'),
    path('ai/links/', LinksView.as_view(), name='ai-links'),
    path('ai/plan/', PlanView.as_view(), name='ai-plan'),
    path('ai/food-hint/', FoodHintView.as_view(), name='ai-food-hint'),
    path('ai/memory/', MemoryView.as_view(), name='ai-memory'),
    path('ai/memory/summary/', SummaryView.as_view(),
         name='ai-memory-summary'),
    path('ai/memory/<int:pk>/', MemoryFactView.as_view(),
         name='ai-memory-fact'),
]
