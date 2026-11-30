from django.test import TestCase
from rest_framework.test import APIClient

from .models import AuthToken, User

STRONG = "Correct-horse-battery-9"


class UserAdministrationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", password=STRONG, role=User.Role.ADMIN)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AuthToken.issue(self.admin)}")

    def create(self, **overrides):
        payload = {"username": "new_tech", "password": STRONG, "role": "technician"}
        payload.update(overrides)
        return self.client.post("/api/users/", payload, format="json")

    def test_admin_creates_user_who_can_log_in(self):
        self.assertEqual(self.create().status_code, 201)
        res = APIClient().post("/api/auth/login/", {"username": "new_tech", "password": STRONG}, format="json")
        self.assertEqual(res.status_code, 200)

    def test_cannot_create_admin_or_duplicate_or_weak_password(self):
        self.assertEqual(self.create(role="admin").status_code, 400)
        self.create()
        self.assertEqual(self.create(username="NEW_TECH").status_code, 400)
        self.assertEqual(self.create(username="other", password="short").status_code, 400)

    def test_deactivation_revokes_sessions_and_login(self):
        user_id = self.create().data["id"]
        user = User.objects.get(pk=user_id)
        session = APIClient()
        session.credentials(HTTP_AUTHORIZATION=f"Bearer {AuthToken.issue(user)}")
        self.assertEqual(session.get("/api/auth/me/").status_code, 200)

        res = self.client.patch(f"/api/users/{user_id}/", {"is_active": False}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(session.get("/api/auth/me/").status_code, 401)
        login = APIClient().post("/api/auth/login/", {"username": "new_tech", "password": STRONG}, format="json")
        self.assertEqual(login.status_code, 401)

    def test_password_reset(self):
        user_id = self.create().data["id"]
        new = "Another-strong-pass-42"
        self.assertEqual(self.client.post(f"/api/users/{user_id}/password/", {"password": new}, format="json").status_code, 204)
        self.assertTrue(User.objects.get(pk=user_id).check_password(new))

    def test_admin_accounts_are_protected(self):
        res = self.client.patch(f"/api/users/{self.admin.id}/", {"is_active": False}, format="json")
        self.assertEqual(res.status_code, 403)
        self.assertTrue(User.objects.get(pk=self.admin.id).is_active)

    def test_role_change(self):
        user_id = self.create().data["id"]
        res = self.client.patch(f"/api/users/{user_id}/", {"role": "auditor"}, format="json")
        self.assertEqual(res.data["role"], "auditor")
