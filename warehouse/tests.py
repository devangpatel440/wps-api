from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import AuthToken, User

from .management.commands.seed_demo import ensure_grid, ensure_shuttle
from .models import Location, Movement, Pallet, Shuttle
from .services import occupancy_history


def make_user(role, username=None):
    return User.objects.create_user(username=username or role, password="irrelevant-pass-123", role=role)


class WarehouseTestCase(TestCase):
    def setUp(self):
        ensure_grid()
        ensure_shuttle()
        self.admin = make_user(User.Role.ADMIN)
        self.auditor = make_user(User.Role.AUDITOR)
        self.tech = make_user(User.Role.TECHNICIAN)

    def client_for(self, user):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {AuthToken.issue(user)}")
        return client

    def load(self, client, **overrides):
        payload = {
            "pallet_number": "plt-1",
            "barcode": "1234567890",
            "item_name": "  Copy   paper ",
            "quantity": 10,
            "destination": "b2",
        }
        payload.update(overrides)
        return client.post("/api/operations/load/", payload, format="json")


class AuthAndPermissionTests(WarehouseTestCase):
    def test_health_is_public(self):
        self.assertEqual(APIClient().get("/health/").status_code, 200)

    def test_data_requires_login(self):
        self.assertEqual(APIClient().get("/api/locations/").status_code, 401)

    def test_login_and_me(self):
        client = APIClient()
        res = client.post("/api/auth/login/", {"username": "technician", "password": "irrelevant-pass-123"}, format="json")
        self.assertEqual(res.status_code, 200)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['token']}")
        self.assertEqual(client.get("/api/auth/me/").data["role"], "technician")

    def test_wrong_password_rejected(self):
        res = APIClient().post("/api/auth/login/", {"username": "technician", "password": "nope"}, format="json")
        self.assertEqual(res.status_code, 401)

    def test_expired_token_rejected(self):
        key = AuthToken.issue(self.tech)
        AuthToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {key}")
        self.assertEqual(client.get("/api/locations/").status_code, 401)

    def test_auditor_cannot_load_or_unload(self):
        client = self.client_for(self.auditor)
        self.assertEqual(self.load(client).status_code, 403)
        self.assertEqual(client.post("/api/operations/unload/", {"location": "B2"}, format="json").status_code, 403)
        self.assertFalse(Pallet.objects.exists())

    def test_technician_cannot_see_dashboard_or_users(self):
        client = self.client_for(self.tech)
        self.assertEqual(client.get("/api/dashboard/").status_code, 403)
        self.assertEqual(client.get("/api/users/").status_code, 403)

    def test_every_role_can_view_map_and_shuttle(self):
        for user in (self.admin, self.auditor, self.tech):
            client = self.client_for(user)
            self.assertEqual(len(client.get("/api/locations/").data["locations"]), 25)
            self.assertEqual(client.get("/api/shuttles/").data[0]["identifier"], "SHUTTLE-01")


class LoadUnloadTests(WarehouseTestCase):
    def test_load_normalises_and_records_movement(self):
        res = self.load(self.client_for(self.tech))
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["pallet_number"], "PLT-1")
        self.assertEqual(res.data["item_name"], "Copy paper")
        self.assertEqual(res.data["location"], "B2")
        move = Movement.objects.get()
        self.assertEqual((move.kind, move.from_location.code, move.to_location.code), ("load", "A1", "B2"))

    def test_admin_can_load(self):
        self.assertEqual(self.load(self.client_for(self.admin)).status_code, 201)

    def test_cannot_load_into_transfer_point(self):
        res = self.load(self.client_for(self.tech), destination="A1")
        self.assertEqual(res.status_code, 400)
        self.assertIn("destination", res.data)

    def test_cannot_load_into_occupied_location(self):
        client = self.client_for(self.tech)
        self.load(client)
        res = self.load(client, pallet_number="PLT-2", barcode="999999")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(Pallet.objects.count(), 1)

    def test_duplicate_in_stock_pallet_number_and_barcode_rejected(self):
        client = self.client_for(self.tech)
        self.load(client)
        res = self.load(client, destination="C3")
        self.assertEqual(res.status_code, 400)
        self.assertIn("pallet_number", res.data)
        self.assertIn("barcode", res.data)

    def test_field_validation(self):
        res = self.load(self.client_for(self.tech), quantity=0, pallet_number="bad number!", destination="Z9")
        self.assertEqual(res.status_code, 400)
        self.assertIn("quantity", res.data)
        self.assertIn("pallet_number", res.data)

    def test_unload_frees_location_and_allows_reuse_of_number(self):
        client = self.client_for(self.tech)
        pallet_id = self.load(client).data["id"]
        res = client.post("/api/operations/unload/", {"location": "B2", "pallet_id": pallet_id}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "unloaded")
        b2 = next(l for l in client.get("/api/locations/").data["locations"] if l["code"] == "B2")
        self.assertFalse(b2["occupied"])
        # The same physical pallet may re-enter later.
        self.assertEqual(self.load(client).status_code, 201)

    def test_unload_empty_location_conflicts(self):
        res = self.client_for(self.tech).post("/api/operations/unload/", {"location": "B2"}, format="json")
        self.assertEqual(res.status_code, 409)

    def test_stale_unload_is_refused(self):
        client = self.client_for(self.tech)
        old_id = self.load(client).data["id"]
        client.post("/api/operations/unload/", {"location": "B2", "pallet_id": old_id}, format="json")
        self.load(client, pallet_number="PLT-NEW", barcode="55555")
        res = client.post("/api/operations/unload/", {"location": "B2", "pallet_id": old_id}, format="json")
        self.assertEqual(res.status_code, 409)
        self.assertTrue(Pallet.objects.filter(pallet_number="PLT-NEW", status="in_stock").exists())

    def test_unavailable_shuttle_blocks_operations(self):
        Shuttle.objects.update(status=Shuttle.Status.MAINTENANCE)
        self.assertEqual(self.load(self.client_for(self.tech)).status_code, 409)


class DashboardAndHistoryTests(WarehouseTestCase):
    def test_history_counts_pallets_present_at_end_of_day(self):
        now = timezone.now()
        b2, c3 = Location.objects.get(code="B2"), Location.objects.get(code="C3")
        # In stock from 3 days ago until 1 day ago, then a second pallet still in stock.
        Pallet.objects.create(pallet_number="OLD", barcode="1111", item_name="x", quantity=1, location=b2,
                              loaded_at=now - timedelta(days=3), status="unloaded", unloaded_at=now - timedelta(days=1))
        Pallet.objects.create(pallet_number="NOW", barcode="2222", item_name="x", quantity=1, location=c3,
                              loaded_at=now - timedelta(days=2))
        history = occupancy_history(7, now)
        self.assertEqual(len(history), 7)
        self.assertEqual(history[-1]["occupied"], 1)  # today == live state
        self.assertEqual(history[-3]["occupied"], 2)  # two days ago both were stored
        self.assertEqual(history[0]["occupied"], 0)
        self.assertTrue(all(h["occupied"] + h["free"] == 24 for h in history))

    def test_dashboard_today_matches_map(self):
        self.load(self.client_for(self.tech))
        data = self.client_for(self.auditor).get("/api/dashboard/").data
        self.assertEqual((data["occupied"], data["free"]), (1, 23))
        self.assertEqual(data["history"][-1]["occupied"], 1)


class SeedCommandTests(TestCase):
    def test_seed_is_idempotent_and_keeps_real_data(self):
        env = {
            "EVAL_ADMIN_PASSWORD": "seed-admin-pass-1",
            "EVAL_AUDITOR_PASSWORD": "seed-auditor-pass-1",
            "EVAL_TECHNICIAN_PASSWORD": "seed-tech-pass-1",
        }
        with self.settings():
            import os
            from unittest import mock

            with mock.patch.dict(os.environ, env):
                call_command("seed_demo", stdout=StringIO())
                pallets = Pallet.objects.count()
                make_user(User.Role.TECHNICIAN, "real_user")
                call_command("seed_demo", stdout=StringIO())
        self.assertEqual(User.objects.filter(username__startswith="demo_").count(), 3)
        self.assertEqual(Pallet.objects.count(), pallets)
        self.assertTrue(User.objects.filter(username="real_user").exists())
        self.assertEqual(Location.objects.count(), 25)
        self.assertTrue(User.objects.get(username="demo_auditor").check_password("seed-auditor-pass-1"))
