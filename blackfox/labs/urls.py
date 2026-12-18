from django.urls import path

from .views import (
    AskView, LabsView, MarkerView, NudgeView, ReadView, ReportView,
)

urlpatterns = [
    path('labs/', LabsView.as_view(), name='labs'),
    path('labs/read/', ReadView.as_view(), name='labs-read'),
    path('labs/nudge/', NudgeView.as_view(), name='labs-nudge'),
    path('labs/ask/', AskView.as_view(), name='labs-ask'),
    path('labs/markers/<str:key>/', MarkerView.as_view(),
         name='labs-marker'),
    path('labs/<int:pk>/', ReportView.as_view(), name='labs-report'),
]
