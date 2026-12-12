from django.contrib.auth import get_user_model
from django.core.cache import cache
from djoser import signals
from djoser.views import UserViewSet
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.serializers import ValidationError

from api.permissions import IsClient

from api.filters import UniversalUserCoachFilter
from coaching.access import visible
from users.confirm import confirm, send_confirmation, user_from_link

User = get_user_model()

admin_delete_message = 'Administrator users cannot be deleted'
link_invalid_message = ('Ссылка устарела. Войдите в приложение и нажмите '
                        '«Отправить письмо ещё раз».')
resend_wait_message = 'Письмо уже отправлено — подождите минуту.'


class CustomUserViewSet(UserViewSet):
    """ViewSet for viewing and editing User instances."""

    filterset_class = UniversalUserCoachFilter

    def get_queryset(self):
        queryset = User.objects.select_related(
            'project_user__coach',
            'coach_profile',
        )
        if self.action in ('list', 'retrieve'):
            # Admins see everyone; a coach — their own clients; anyone
            # else — only themselves. (Coaches for everyone: /api/coaches/.)
            return visible(self.request.user, queryset, field='pk')
        return queryset

    def perform_create(self, serializer, *args, **kwargs):
        # djoser's own sends the letter inside the request: a slow mail
        # server held up «Создать аккаунт». Here it goes in the background.
        user = serializer.save(*args, **kwargs)
        signals.user_registered.send(
            sender=self.__class__, user=user, request=self.request)
        send_confirmation(self.request, user)

    def perform_update(self, serializer, *args, **kwargs):
        serializer.save(*args, **kwargs)
        user = serializer.instance
        signals.user_updated.send(
            sender=self.__class__, user=user, request=self.request)
        if getattr(user, 'email_changed', False):
            send_confirmation(self.request, user)

    @action(['post'], detail=False)
    def activation(self, request, *args, **kwargs):
        """The letter's link: the e-mail is confirmed. Opening it twice is
        fine."""

        user = user_from_link(User, request.data.get('uid'),
                              request.data.get('token'))
        if user is None:
            return Response({'detail': link_invalid_message},
                            status=status.HTTP_400_BAD_REQUEST)
        confirm(user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(['post'], detail=False, url_path='me/confirm-email',
            permission_classes=[IsAuthenticated])
    def resend_confirmation(self, request, *args, **kwargs):
        """«Отправить письмо ещё раз» — at most once a minute."""

        user = request.user
        if user.email_confirmed:
            return Response(status=status.HTTP_204_NO_CONTENT)
        key = f'confirm-email-sent-{user.pk}'
        if cache.get(key):
            return Response({'detail': resend_wait_message},
                            status=status.HTTP_429_TOO_MANY_REQUESTS)
        cache.set(key, True, 60)
        send_confirmation(request, user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def get_permissions(self):
        # DELETE /api/users/me/ — a client deletes their own account (the
        # law on personal data and the app stores require it). Deleting
        # anyone else stays with the admin (settings: user_delete).
        if (self.action == 'me' and self.request
                and self.request.method == 'DELETE'):
            return [IsAuthenticated(), IsClient()]
        return super().get_permissions()

    def destroy(self, request, *args, **kwargs):
        # djoser's own logs the user out through its token model, which
        # this project doesn't use (JWT): the tokens just stop working once
        # the user is gone.
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data)
        serializer.is_valid(raise_exception=True)
        if instance == request.user:
            # Their questionnaires (name, contact, health answers) outlive
            # an account deleted by an admin, but not one the person
            # deleted themselves.
            instance.questionnaires.all().delete()
        self.perform_destroy(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_destroy(self, instance):
        if instance.role == User.Roles.ADMIN:
            raise ValidationError(admin_delete_message)
        super().perform_destroy(instance)
