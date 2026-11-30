"""Warehouse operations. All state changes go through these functions.

Each operation runs in one transaction and first locks the single shuttle row, so
operations are serialised exactly like a real one-shuttle system (on Postgres;
SQLite serialises writers anyway). Partial unique constraints on ``Pallet`` are the
last line of defence if two requests still race.
"""

from datetime import datetime, time, timedelta
from datetime import timezone as dt_timezone

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError

from .models import STORAGE_CAPACITY, TRANSFER_CODE, Location, Movement, Pallet, Shuttle


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The warehouse state changed. Refresh and try again."
    default_code = "conflict"


def _lock_available_shuttle() -> Shuttle:
    shuttle = Shuttle.objects.select_for_update().order_by("id").first()
    if shuttle is None:
        raise Conflict("No shuttle is configured, so pallets cannot be moved.", "shuttle_missing")
    if shuttle.status in Shuttle.UNAVAILABLE:
        raise Conflict(
            f"Shuttle {shuttle.identifier} is {shuttle.get_status_display().lower()} and cannot move pallets.",
            "shuttle_unavailable",
        )
    return shuttle


def _storage_location(code: str, field: str) -> Location:
    location = Location.objects.select_for_update().filter(code=code.strip().upper()).first()
    if location is None:
        raise ValidationError({field: [f"Location {code} does not exist."]})
    if not location.is_storage:
        raise ValidationError({field: [f"{location.code} is the transfer point, not a storage location."]})
    return location


def load_pallet(*, user, pallet_number: str, barcode: str, item_name: str, quantity: int, destination: str) -> Pallet:
    """Palletise at A1 and move the pallet to ``destination``."""
    with transaction.atomic():
        shuttle = _lock_available_shuttle()
        location = _storage_location(destination, "destination")
        occupant = Pallet.objects.filter(location=location, status=Pallet.Status.IN_STOCK).first()
        if occupant:
            raise Conflict(
                f"{location.code} is already occupied by pallet {occupant.pallet_number}.", "location_occupied"
            )
        errors = {}
        same_number = Pallet.objects.filter(pallet_number=pallet_number, status=Pallet.Status.IN_STOCK).first()
        if same_number:
            errors["pallet_number"] = [f"Pallet {pallet_number} is already in stock at {same_number.location.code}."]
        same_barcode = Pallet.objects.filter(barcode=barcode, status=Pallet.Status.IN_STOCK).first()
        if same_barcode:
            errors["barcode"] = [f"Barcode {barcode} is already in stock at {same_barcode.location.code}."]
        if errors:
            raise ValidationError(errors)

        now = timezone.now()
        try:
            with transaction.atomic():
                pallet = Pallet.objects.create(
                    pallet_number=pallet_number,
                    barcode=barcode,
                    item_name=item_name,
                    quantity=quantity,
                    location=location,
                    loaded_at=now,
                    loaded_by=user,
                )
        except IntegrityError:
            raise Conflict("Another operation changed this location at the same time. Refresh and try again.")
        Movement.objects.create(
            kind=Movement.Kind.LOAD,
            pallet=pallet,
            from_location=Location.objects.get(code=TRANSFER_CODE),
            to_location=location,
            performed_by=user,
            created_at=now,
        )
        shuttle.last_operation_at = now
        shuttle.save(update_fields=["last_operation_at", "updated_at"])
        return pallet


def unload_pallet(*, user, location_code: str, pallet_id: int | None = None) -> Pallet:
    """Return the pallet at ``location_code`` to A1; it then leaves warehouse stock.

    ``pallet_id`` is the pallet the user saw. If the location now holds a different
    pallet (changed in another session), the request is refused instead of unloading
    something the user did not intend to.
    """
    with transaction.atomic():
        shuttle = _lock_available_shuttle()
        location = _storage_location(location_code, "location")
        pallet = (
            Pallet.objects.select_for_update().filter(location=location, status=Pallet.Status.IN_STOCK).first()
        )
        if pallet is None:
            raise Conflict(f"{location.code} is already empty.", "location_empty")
        if pallet_id is not None and pallet.id != pallet_id:
            raise Conflict(
                f"{location.code} now holds pallet {pallet.pallet_number}, not the one you selected. "
                "Review the refreshed map before unloading.",
                "pallet_changed",
            )
        now = timezone.now()
        pallet.status = Pallet.Status.UNLOADED
        pallet.unloaded_at = now
        pallet.unloaded_by = user
        pallet.save(update_fields=["status", "unloaded_at", "unloaded_by"])
        Movement.objects.create(
            kind=Movement.Kind.UNLOAD,
            pallet=pallet,
            from_location=location,
            to_location=Location.objects.get(code=TRANSFER_CODE),
            performed_by=user,
            created_at=now,
        )
        shuttle.last_operation_at = now
        shuttle.save(update_fields=["last_operation_at", "updated_at"])
        return pallet


def occupied_at(moment: datetime) -> int:
    """Number of storage locations holding a pallet at ``moment``."""
    return (
        Pallet.objects.filter(loaded_at__lte=moment)
        .filter(Q(unloaded_at__isnull=True) | Q(unloaded_at__gt=moment))
        .count()
    )


def occupancy_history(days: int = 7, now: datetime | None = None) -> list[dict]:
    """Daily occupancy for the last ``days`` UTC days, oldest first.

    A past day's value is the occupancy at the end of that day (23:59:59.999999 UTC);
    today's value is the occupancy right now, so it always equals the live map.
    Values are derived from pallet load/unload timestamps, not stored separately.
    """
    now = (now or timezone.now()).astimezone(dt_timezone.utc)
    today = now.date()
    first_day = today - timedelta(days=days - 1)
    start = datetime.combine(first_day, time.min, tzinfo=dt_timezone.utc)
    activity = {
        (row["day"], row["kind"]): row["n"]
        for row in Movement.objects.filter(created_at__gte=start)
        .annotate(day=TruncDate("created_at"))
        .values("day", "kind")
        .annotate(n=Count("id"))
    }
    result = []
    for offset in range(days):
        day = first_day + timedelta(days=offset)
        moment = now if day == today else datetime.combine(day, time.max, tzinfo=dt_timezone.utc)
        occupied = occupied_at(moment)
        result.append(
            {
                "date": day.isoformat(),
                "occupied": occupied,
                "free": STORAGE_CAPACITY - occupied,
                "loads": activity.get((day, Movement.Kind.LOAD), 0),
                "unloads": activity.get((day, Movement.Kind.UNLOAD), 0),
                "as_of": moment.isoformat(),
            }
        )
    return result
