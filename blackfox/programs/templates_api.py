from rest_framework import generics, serializers
from rest_framework.permissions import IsAuthenticated

from api.permissions import IsAdminOrCoach
from programs.models import WorkoutTemplate


class TemplateSerializer(serializers.ModelSerializer):
    owner = serializers.HiddenField(default=serializers.CurrentUserDefault())

    class Meta:
        model = WorkoutTemplate
        fields = ('id', 'title', 'kind', 'body', 'owner')

    def validate(self, attrs):
        if WorkoutTemplate.objects.filter(
            owner=attrs['owner'],
            kind=attrs['kind'],
            title__iexact=attrs['title'],
        ).exists():
            raise serializers.ValidationError(
                {'title': 'Выберите другое название.'}
            )
        return attrs


class OwnedTemplates:
    permission_classes = (IsAuthenticated, IsAdminOrCoach)
    serializer_class = TemplateSerializer

    def get_queryset(self):
        return WorkoutTemplate.objects.filter(owner=self.request.user)


class TemplatesView(OwnedTemplates, generics.ListCreateAPIView):
    pagination_class = None


class RemoveTemplateView(OwnedTemplates, generics.DestroyAPIView):
    pass
