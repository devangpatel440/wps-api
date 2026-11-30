from django.utils import timezone
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication, get_authorization_header

from .models import AuthToken


class ExpiringTokenAuthentication(BaseAuthentication):
    """``Authorization: Bearer <key>`` with server-side expiry and revocation."""

    keyword = b"bearer"

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != self.keyword:
            return None
        if len(parts) != 2:
            raise exceptions.AuthenticationFailed("Invalid authorization header.")
        key = parts[1].decode(errors="ignore")
        token = AuthToken.objects.select_related("user").filter(digest=AuthToken.hash_key(key)).first()
        if token is None:
            raise exceptions.AuthenticationFailed("Invalid or expired session.")
        if token.expires_at <= timezone.now():
            token.delete()
            raise exceptions.AuthenticationFailed("Session expired. Please sign in again.")
        if not token.user.is_active:
            raise exceptions.AuthenticationFailed("This account has been deactivated.")
        return (token.user, token)

    def authenticate_header(self, request):
        return "Bearer"
