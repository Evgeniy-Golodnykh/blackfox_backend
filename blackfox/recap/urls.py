from django.urls import path

from recap.views import RecapsView, RecapView

urlpatterns = [
    path('recaps/', RecapsView.as_view(), name='recaps'),
    path('recaps/<str:kind>/<str:start>/', RecapView.as_view(),
         name='recap'),
]
