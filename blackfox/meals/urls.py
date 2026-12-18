from django.urls import path

from .views import (
    BarcodeView, EntryView, FatSecretEntryView, LabelView, MealsView,
    OwnView, PhotoView, SearchView, TextView,
)

urlpatterns = [
    path('meals/', MealsView.as_view(), name='meals'),
    path('meals/photo/', PhotoView.as_view(), name='meals-photo'),
    path('meals/text/', TextView.as_view(), name='meals-text'),
    path('meals/search/', SearchView.as_view(), name='meals-search'),
    path('meals/label/', LabelView.as_view(), name='meals-label'),
    path('meals/own/', OwnView.as_view(), name='meals-own'),
    path('meals/barcode/<str:code>/', BarcodeView.as_view(),
         name='meals-barcode'),
    path('meals/<int:pk>/', EntryView.as_view(), name='meals-entry'),
    path('meals/fatsecret/<str:entry_id>/', FatSecretEntryView.as_view(),
         name='meals-fatsecret-entry'),
]
