from django.urls import path

from coaching.weekly import ClientWeekly, CoachWeekly

urlpatterns = [
    path('weekly/', ClientWeekly.as_view()),
    path('coach/weekly/', CoachWeekly.as_view()),
]
