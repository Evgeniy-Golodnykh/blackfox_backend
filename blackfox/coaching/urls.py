from django.urls import path

from coaching.views import (
    AssignCoachView, AttentionView, ClientQuestionnaireView, CoachesView,
    DayCommentsView, DayCommentView,
    InviteCardView, JoinView, MyApplicationInviteSentView,
    MyApplicationInviteView, MyApplicationLinkView, MyApplicationsView,
    MyApplicationView, MyClientsView, MyInviteView,
)

urlpatterns = [
    path('coach/invite/', MyInviteView.as_view(), name='coach-invite'),
    path('coach/invite/<str:code>/', InviteCardView.as_view(),
         name='coach-invite-card'),
    path('coach/join/', JoinView.as_view(), name='coach-join'),
    path('coach/assign/', AssignCoachView.as_view(), name='coach-assign'),
    path('coach/clients/', MyClientsView.as_view(), name='coach-clients'),
    path('coach/attention/', AttentionView.as_view(),
         name='coach-attention'),
    path('coach/clients/<str:username>/questionnaire/',
         ClientQuestionnaireView.as_view(), name='coach-client-questionnaire'),
    path('coach/applications/', MyApplicationsView.as_view(),
         name='coach-applications'),
    path('coach/applications/<int:pk>/', MyApplicationView.as_view(),
         name='coach-application'),
    path('coach/applications/<int:pk>/invite/',
         MyApplicationInviteView.as_view(), name='coach-application-invite'),
    path('coach/applications/<int:pk>/invite-sent/',
         MyApplicationInviteSentView.as_view(),
         name='coach-application-invite-sent'),
    path('coach/applications/<int:pk>/link/',
         MyApplicationLinkView.as_view(), name='coach-application-link'),
    path('day-comments/', DayCommentsView.as_view(), name='day-comments'),
    path('day-comments/<str:username>/<str:date>/', DayCommentView.as_view(),
         name='day-comment'),
    path('coaches/', CoachesView.as_view(), name='coaches'),
]
