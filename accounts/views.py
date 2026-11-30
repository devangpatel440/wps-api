from django.contrib.auth import authenticate
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import AuthToken, User
from .permissions import IsAdmin
from .serializers import (
    LoginSerializer,
    PasswordResetSerializer,
    UserCreateSerializer,
    UserSerializer,
    UserUpdateSerializer,
)


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        data = LoginSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        # ModelBackend rejects inactive users, so deactivated accounts cannot sign in.
        user = authenticate(request, **data.validated_data)
        if user is None:
            return Response({"detail": "Invalid username or password."}, status=status.HTTP_401_UNAUTHORIZED)
        user.last_login = timezone.now()
        user.save(update_fields=["last_login"])
        return Response({"token": AuthToken.issue(user), "user": UserSerializer(user).data})


class LogoutView(APIView):
    def post(self, request):
        if isinstance(request.auth, AuthToken):
            request.auth.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    def get(self, request):
        return Response(UserSerializer(request.user).data)


def _editable_target(pk: int, actor: User) -> User:
    """Admins manage auditors/technicians only; admin accounts (incl. self) are protected."""
    target = get_object_or_404(User, pk=pk)
    if target.role == User.Role.ADMIN:
        raise PermissionDenied("Admin accounts cannot be changed from the application.")
    return target


class UserListCreateView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request):
        users = User.objects.order_by("username")
        return Response(UserSerializer(users, many=True).data)

    def post(self, request):
        serializer = UserCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


class UserDetailView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request, pk):
        return Response(UserSerializer(get_object_or_404(User, pk=pk)).data)

    @transaction.atomic
    def patch(self, request, pk):
        target = _editable_target(pk, request.user)
        serializer = UserUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        for field, value in serializer.validated_data.items():
            setattr(target, field, value)
        target.save()
        if serializer.validated_data.get("is_active") is False or "role" in serializer.validated_data:
            # Revoke sessions so access removal / role change applies immediately.
            target.auth_tokens.all().delete()
        return Response(UserSerializer(target).data)


class UserPasswordView(APIView):
    permission_classes = [IsAdmin]

    @transaction.atomic
    def post(self, request, pk):
        target = _editable_target(pk, request.user)
        serializer = PasswordResetSerializer(data=request.data, context={"user": target})
        serializer.is_valid(raise_exception=True)
        target.set_password(serializer.validated_data["password"])
        target.save(update_fields=["password"])
        target.auth_tokens.all().delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
