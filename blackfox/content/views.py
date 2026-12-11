from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated

from api.permissions import IsAdmin
from content.models import Article, Video
from content.serializers import (
    ArticleDetailSerializer, ArticleSerializer, VideoSerializer,
)


class ArticleViewSet(viewsets.ModelViewSet):
    """ViewSet for viewing and editing Article instances."""

    queryset = Article.objects.select_related('content')
    serializer_class = ArticleSerializer

    def get_queryset(self):
        # Hidden ones: clients don't see them in the list (the topic is in
        # the course); the admin does, marked. Opening one still works.
        queryset = super().get_queryset()
        is_admin = getattr(self.request.user, 'role', None) == 'admin'
        if self.action == 'list' and not is_admin:
            return queryset.filter(is_hidden=False)
        return queryset

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return ArticleDetailSerializer
        return ArticleSerializer

    def get_permissions(self):
        if self.action in ('list', 'retrieve'):
            return [IsAuthenticated()]
        return [IsAdmin()]


class VideoViewSet(viewsets.ModelViewSet):
    """ViewSet for viewing and editing Video instances."""

    queryset = Video.objects.all()
    serializer_class = VideoSerializer

    def get_permissions(self):
        if self.action in ('list', 'retrieve'):
            return [IsAuthenticated()]
        return [IsAdmin()]
