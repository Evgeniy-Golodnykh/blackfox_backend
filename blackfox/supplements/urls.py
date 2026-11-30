from django.urls import path

from supplements.views import (
    AnswerView, ClientRecommendationView, ClientSupplementsView, ItemsView,
    ItemView, LogView, SettingsView, SupplementsView,
)

urlpatterns = [
    path('supplements/', SupplementsView.as_view(), name='supplements'),
    path('supplements/items/', ItemsView.as_view(),
         name='supplement-items'),
    path('supplements/items/<int:pk>/', ItemView.as_view(),
         name='supplement-item'),
    path('supplements/items/<int:pk>/<str:answer>/', AnswerView.as_view(),
         name='supplement-answer'),
    path('supplements/settings/', SettingsView.as_view(),
         name='supplement-settings'),
    path('supplements/log/', LogView.as_view(), name='supplement-log'),
    path('coach/clients/<str:username>/supplements/',
         ClientSupplementsView.as_view(), name='client-supplements'),
    path('coach/clients/<str:username>/supplements/<int:pk>/',
         ClientRecommendationView.as_view(),
         name='client-recommendation'),
]
