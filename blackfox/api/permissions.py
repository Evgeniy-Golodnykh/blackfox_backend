from rest_framework import permissions


class IsAdmin(permissions.BasePermission):
    """Object-level permission to only allow admins to edit."""

    message = 'Only admin can perform this.'

    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.is_admin


class IsAdminOrCoach(permissions.BasePermission):
    """Object-level permission to only allow admins or coachs to edit."""

    message = 'Only admin or coach can perform this.'

    def has_permission(self, request, view):
        return request.user.is_authenticated and (
            request.user.is_admin or request.user.is_coach
        )


class IsClient(permissions.BasePermission):
    """Only a client (role «user») — e.g. deleting their own account. A
    coach's or an admin's account is removed by an admin: a coach's clients
    hang on it."""

    message = 'Аккаунт тренера или администратора удаляет администратор.'

    def has_permission(self, request, view):
        return (request.user.is_authenticated
                and request.user.role == request.user.Roles.USER)
