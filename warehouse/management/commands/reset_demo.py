"""DESTRUCTIVE: wipe warehouse data and re-seed. Limited to an explicitly chosen SQLite file.

Refuses to run unless --yes is passed, SQLITE_PATH is set, and no DATABASE_URL is set,
so it can never touch the hosted Postgres database. User accounts are kept.
"""

import os

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from warehouse.models import Movement, Pallet, Shuttle


class Command(BaseCommand):
    help = "Delete all pallets/movements in the SQLite evaluation database and re-run seed_demo."

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Confirm the destructive reset.")

    def handle(self, *args, **options):
        if os.environ.get("DATABASE_URL"):
            raise CommandError("Refusing to reset: DATABASE_URL is set (hosted database).")
        if connection.vendor != "sqlite" or not os.environ.get("SQLITE_PATH"):
            raise CommandError("Refusing to reset: set SQLITE_PATH to the evaluation database file explicitly.")
        if not options["yes"]:
            raise CommandError(f"This deletes all pallets in {os.environ['SQLITE_PATH']}. Re-run with --yes.")
        with transaction.atomic():
            Movement.objects.all().delete()
            Pallet.objects.all().delete()
            Shuttle.objects.all().delete()
        self.stdout.write(self.style.WARNING("Warehouse data deleted."))
        call_command("seed_demo", stdout=self.stdout, stderr=self.stderr)
