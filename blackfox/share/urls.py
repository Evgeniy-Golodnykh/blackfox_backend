from django.urls import path

from .views import FileView, ImageView, LinkView, OptionsView, SendView

urlpatterns = [
    path('share/options/', OptionsView.as_view(), name='share-options'),
    path('share/image/', ImageView.as_view(), name='share-image'),
    path('share/link/', LinkView.as_view(), name='share-link'),
    path('share/file/<str:token>/', FileView.as_view(), name='share-file'),
    path('share/send/', SendView.as_view(), name='share-send'),
]
