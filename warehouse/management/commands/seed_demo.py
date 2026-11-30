"""Idempotent demo setup: grid, shuttle, demo accounts and sample history.

Safe to run repeatedly:
* locations and the shuttle are created only if missing;
* demo accounts are created or updated from EVAL_* variables (passwords are never
  hard-coded; a missing password leaves an existing account untouched);
* sample pallet history is generated only when the warehouse has no pallets at all,
  so real (non-demo) data is never overwritten or duplicated.
"""

import os
import random
from datetime import datetime, time, timedelta
from datetime import timezone as dt_timezone

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from warehouse.models import COLUMNS, ROWS, TRANSFER_CODE, Location, Movement, Pallet, Shuttle

User = get_user_model()

DEMO_ACCOUNTS = [
    ("ADMIN", "demo_admin", User.Role.ADMIN),
    ("AUDITOR", "demo_auditor", User.Role.AUDITOR),
    ("TECHNICIAN", "demo_technician", User.Role.TECHNICIAN),
]

HISTORY_SEED = 20261201
HISTORY_DAYS = 14
ITEMS = [
    "Bottled water 500ml",
    "Copy paper A4",
    "Canned tomatoes",
    "Laundry detergent",
    "Dog food 10kg",
    "Office chairs",
    "LED bulbs",
    "Cardboard boxes",
    "Hand sanitiser",
    "Rice 5kg",
    "Coffee beans",
    "Paper towels",
]


def ensure_grid() -> int:
    created = 0
    for row in ROWS:
        for column in COLUMNS:
            code = f"{column}{row}"
            _, was_created = Location.objects.get_or_create(
                code=code,
                defaults={
                    "column": column,
                    "row": row,
                    "kind": Location.Kind.TRANSFER if code == TRANSFER_CODE else Location.Kind.STORAGE,
                },
            )
            created += was_created
    return created


def ensure_shuttle() -> bool:
    _, created = Shuttle.objects.get_or_create(
        identifier="SHUTTLE-01", defaults={"status": Shuttle.Status.IDLE, "battery_percent": 87}
    )
    return created


def generate_history(technician, now: datetime) -> int:
    """Deterministic 14-day simulation ending yesterday; what remains in stock is the current state."""
    rng = random.Random(HISTORY_SEED)
    storage = list(Location.objects.filter(kind=Location.Kind.STORAGE).order_by("row", "column"))
    transfer = Location.objects.get(code=TRANSFER_CODE)
    today = now.astimezone(dt_timezone.utc).date()
    in_stock: dict[int, Pallet] = {}  # location id -> pallet
    pallets: list[Pallet] = []
    events: list[tuple[datetime, str, Pallet]] = []
    serial = 1000

    for day_index in range(HISTORY_DAYS, 0, -1):
        day = today - timedelta(days=day_index)
        target = rng.randint(8, 16)  # occupancy we drift toward this day
        n_unload = rng.randint(1, 3) if in_stock else 0
        n_load = max(0, target - (len(in_stock) - n_unload)) if day_index < HISTORY_DAYS else 10
        hours = iter(sorted(rng.uniform(7, 18) for _ in range(n_unload + n_load)))

        def at(hour: float) -> datetime:
            return datetime.combine(day, time.min, tzinfo=dt_timezone.utc) + timedelta(hours=hour)

        for location_id in rng.sample(sorted(in_stock), min(n_unload, len(in_stock))):
            pallet = in_stock.pop(location_id)
            pallet.status = Pallet.Status.UNLOADED
            pallet.unloaded_at = at(next(hours))
            pallet.unloaded_by = technician
            events.append((pallet.unloaded_at, Movement.Kind.UNLOAD, pallet))

        free = [loc for loc in storage if loc.id not in in_stock]
        for location in rng.sample(free, min(n_load, len(free))):
            serial += 1
            pallet = Pallet(
                pallet_number=f"PLT-{serial}",
                barcode=f"59{rng.randrange(10**10, 10**11)}",
                item_name=rng.choice(ITEMS),
                quantity=rng.randrange(20, 481, 10),
                location=location,
                loaded_at=at(next(hours, 18.5)),
                loaded_by=technician,
            )
            in_stock[location.id] = pallet
            pallets.append(pallet)
            events.append((pallet.loaded_at, Movement.Kind.LOAD, pallet))

    # Each day's unloads take the earliest time slots and only touch pallets loaded on an
    # earlier day, so unloaded_at > loaded_at and a freed location is reused only later.
    for pallet in pallets:
        pallet.save()
    movements = []
    for pallet in pallets:
        movements.append(
            Movement(kind=Movement.Kind.LOAD, pallet=pallet, from_location=transfer, to_location=pallet.location,
                     performed_by=technician, created_at=pallet.loaded_at)
        )
        if pallet.unloaded_at:
            movements.append(
                Movement(kind=Movement.Kind.UNLOAD, pallet=pallet, from_location=pallet.location,
                         to_location=transfer, performed_by=technician, created_at=pallet.unloaded_at)
            )
    Movement.objects.bulk_create(movements)
    return len(pallets)


class Command(BaseCommand):
    help = "Create/update demo accounts and seed the warehouse grid, shuttle and sample history (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument("--skip-history", action="store_true", help="Do not generate sample pallet history.")

    @transaction.atomic
    def handle(self, *args, **options):
        created_locations = ensure_grid()
        self.stdout.write(f"Locations: {Location.objects.count()} ({created_locations} created)")
        self.stdout.write(f"Shuttle: {'created' if ensure_shuttle() else 'already present'}")

        accounts = {}
        for prefix, default_username, role in DEMO_ACCOUNTS:
            username = os.environ.get(f"EVAL_{prefix}_USERNAME") or default_username
            password = os.environ.get(f"EVAL_{prefix}_PASSWORD")
            user = User.objects.filter(username=username).first()
            if user is None and not password:
                self.stderr.write(
                    self.style.WARNING(f"EVAL_{prefix}_PASSWORD not set; demo account '{username}' not created.")
                )
                continue
            if user is None:
                user = User(username=username)
                action = "created"
            else:
                action = "updated"
            user.role = role
            user.is_active = True
            if password:
                user.set_password(password)
            user.save()
            accounts[role] = user
            self.stdout.write(f"Demo {role}: {username} {action}{'' if password else ' (password unchanged)'}")

        if options["skip_history"]:
            self.stdout.write("Sample history: skipped (--skip-history)")
        elif Pallet.objects.exists():
            self.stdout.write("Sample history: pallets already exist, left unchanged")
        else:
            count = generate_history(accounts.get(User.Role.TECHNICIAN), timezone.now())
            in_stock = Pallet.objects.filter(status=Pallet.Status.IN_STOCK).count()
            self.stdout.write(f"Sample history: {count} pallets generated, {in_stock} currently in stock")
        self.stdout.write(self.style.SUCCESS("seed_demo complete"))
