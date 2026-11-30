import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        AUDITOR = "auditor", "Auditor"
        TECHNICIAN = "technician", "Technician"

    role = models.CharField(max_length=16, choices=Role.choices, default=Role.AUDITOR)

    @property
    def is_admin_role(self) -> bool:
        return self.role == self.Role.ADMIN


class AuthToken(models.Model):
    """One token per login session. Only a SHA-256 digest of the key is stored."""

    digest = models.CharField(max_length=64, primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="auth_tokens")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    @staticmethod
    def hash_key(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()

    @classmethod
    def issue(cls, user) -> str:
        """Create a token for ``user`` and return the raw key (shown to the client once)."""
        key = secrets.token_urlsafe(32)
        cls.objects.create(
            digest=cls.hash_key(key),
            user=user,
            expires_at=timezone.now() + timedelta(hours=settings.TOKEN_TTL_HOURS),
        )
        # Opportunistic cleanup keeps the table small without a scheduler.
        cls.objects.filter(expires_at__lt=timezone.now()).delete()
        return key
