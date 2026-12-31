"""URLs for API version 1.1"""

from django.urls import include, path

from activity.cycles import CycleSync
from activity.providers import Sources, webhook
from checkins.whoop_nights import NightsView
from programs.import_whoop import ImportView
from programs.whoop import callback
from programs.connections import Connections
from users.layouts import MyLayouts
from users.admin_api import AdminUserView
from users.analytics import AnalyticsView
from users.milestones import EventView, FactsView
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import (
    TokenObtainPairView, TokenRefreshView,
)

from activity.views import ActivityView
from api.client_errors import ClientErrorView
from checkins.views import (
    WeightsView,
    CheckinsView, ProgressPhotoImageView, ProgressPhotosView,
    ProgressPhotoView,
)
from content.views import ArticleViewSet, VideoViewSet
from questionnaire.views import QuestionnaireViewSet
from training.calories_api import (
    CalorieReviewView, MyPlanChangeView, MyTooLittleView, TooLittleView,
)
from training.manual import ManualFoodView
from training.views import (
    BodyStatsDiaryViewSet, FoodDiaryViewSet, ProjectViewSet,
)
from users.linked import (
    AddCoachAccountView, AddDiaryAccountView, LinkedAccountsView,
    SwitchAccountView,
)
from users.views import CustomUserViewSet

router = DefaultRouter()
router.register('users', CustomUserViewSet, basename='user')
router.register('bodystats', BodyStatsDiaryViewSet, basename='bodystats')
router.register('fooddiary', FoodDiaryViewSet, basename='fooddiary')
router.register('project', ProjectViewSet, basename='project')
router.register('articles', ArticleViewSet, basename='article')
router.register('videos', VideoViewSet, basename='video')
router.register(
    'questionnaire', QuestionnaireViewSet, basename='questionnaire'
)

urlpatterns = [
    path("users/me/layouts/", MyLayouts.as_view()),
    path('integrations/sources/', Sources.as_view()),
    path('integrations/whoop/webhook/', webhook),
    path('integrations/whoop/cycles/', CycleSync.as_view()),
    path('integrations/whoop/nights/', NightsView.as_view()),
    path('integrations/workouts/', ImportView.as_view(lazy=True)),
    path('integrations/whoop/workouts/', ImportView.as_view()),
    path('integrations/whoop/callback/', callback),
    path("users/me/devices/", Connections.as_view()),
    path('signup/',
         CustomUserViewSet.as_view({'post': 'create'}),
         name='signup'),
    path('login/', TokenObtainPairView.as_view(), name='login'),
    path('login/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('fatsecret/', include('fatsecret.urls')),
    path('cycle/', include('cycles.urls')),
    path('checkins/weights/', WeightsView.as_view(), name='checkin-weights'),
    path('checkins/', CheckinsView.as_view(), name='checkins'),
    path('progress-photos/', ProgressPhotosView.as_view(),
         name='progress-photos'),
    path('progress-photos/<int:pk>/', ProgressPhotoView.as_view(),
         name='progress-photo'),
    path('progress-photos/<int:pk>/image/', ProgressPhotoImageView.as_view(),
         name='progress-photo-image'),
    path('calories/mine/', MyPlanChangeView.as_view(), name='my-plan-change'),
    path('calories/mine/too-little/', MyTooLittleView.as_view(),
         name='my-too-little'),
    path('calories/<str:username>/too-little/', TooLittleView.as_view(),
         name='too-little'),
    path('calories/<str:username>/', CalorieReviewView.as_view(),
         name='calorie-review'),
    path('activity/', ActivityView.as_view(), name='activity'),
    path('client-errors/', ClientErrorView.as_view(), name='client-errors'),
    path('admin/analytics/', AnalyticsView.as_view(), name='admin-analytics'),
    path('milestones/facts/', FactsView.as_view(), name='milestone-facts'),
    path('milestones/event/', EventView.as_view(), name='milestone-event'),
    path('users/me/linked/', LinkedAccountsView.as_view(),
         name='linked-accounts'),
    path('users/me/linked/diary/', AddDiaryAccountView.as_view(),
         name='add-diary-account'),
    path('users/me/linked/coach/', AddCoachAccountView.as_view(),
         name='linked-add-coach'),
    path('users/me/linked/<int:pk>/switch/', SwitchAccountView.as_view(),
         name='linked-switch'),
    path('admin/users/<str:username>/', AdminUserView.as_view(),
         name='admin-user'),
    path('', include('aicoach.urls')),
    path('', include('coaching.urls')),
    path('', include('coaching.weekly_urls')),
    path('', include('course.urls')),
    path('', include('labs.urls')),
    path('', include('meals.urls')),
    path('', include('programs.urls')),
    path('', include('recap.urls')),
    path('', include('share.urls')),
    path('', include('supplements.urls')),
    path('', include('tgbot.urls')),
    path('fooddiary/manual/', ManualFoodView.as_view(),
         name='fooddiary-manual'),
    path('', include(router.urls)),
]
