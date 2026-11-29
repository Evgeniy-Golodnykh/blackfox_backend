from django.contrib.auth import get_user_model
from djoser.views import UserViewSet
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.serializers import ValidationError

from api.permissions import IsClient

from api.filters import UniversalUserCoachFilter
from coaching.access import visible

User = get_user_model()

admin_delete_message = 'Administrator users cannot be deleted'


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
