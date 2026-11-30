from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import User


class HasRole(BasePermission):
    """Base class: allow authenticated users whose role is in ``roles``."""

    roles: tuple[str, ...] = ()
    message = "Your role does not allow this action."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.role in self.roles)


class IsAdmin(HasRole):
    roles = (User.Role.ADMIN,)
    message = "Only admins can manage users."


class IsAuditorOrAdmin(HasRole):
    roles = (User.Role.AUDITOR, User.Role.ADMIN)
    message = "Only auditors and admins can view the dashboard."


class IsTechnicianOrAdmin(HasRole):
    roles = (User.Role.TECHNICIAN, User.Role.ADMIN)
    message = "Only technicians and admins can load or unload pallets."


class ReadOnly(BasePermission):
    def has_permission(self, request, view):
        return request.method in SAFE_METHODS
