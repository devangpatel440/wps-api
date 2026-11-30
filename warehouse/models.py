from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

COLUMNS = "ABCDE"
ROWS = range(1, 6)
TRANSFER_CODE = "A1"
STORAGE_CAPACITY = len(COLUMNS) * len(ROWS) - 1  # 24
MAX_QUANTITY = 100_000


class Location(models.Model):
    class Kind(models.TextChoices):
        TRANSFER = "transfer", "Transfer point"
        STORAGE = "storage", "Storage"

    code = models.CharField(max_length=2, unique=True)
    column = models.CharField(max_length=1)
    row = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=16, choices=Kind.choices)

    class Meta:
        ordering = ["row", "column"]
        constraints = [models.UniqueConstraint(fields=["column", "row"], name="unique_grid_cell")]

    def __str__(self):
        return self.code

    @property
    def is_storage(self) -> bool:
        return self.kind == self.Kind.STORAGE


class Pallet(models.Model):
    """A pallet's stay in the warehouse: created on load, closed (UNLOADED) on unload.

    ``location`` is kept after unloading so history and audit show where it was stored.
    The partial unique constraints are the final guard against double-booking a location
    or registering the same pallet/barcode twice while it is in stock.
    """

    class Status(models.TextChoices):
        IN_STOCK = "in_stock", "In stock"
        UNLOADED = "unloaded", "Unloaded"

    pallet_number = models.CharField(max_length=32)
    barcode = models.CharField(max_length=64)
    item_name = models.CharField(max_length=120)
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1), MaxValueValidator(MAX_QUANTITY)])
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="pallets")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.IN_STOCK)
    loaded_at = models.DateTimeField()
    loaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    unloaded_at = models.DateTimeField(null=True, blank=True)
    unloaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-loaded_at"]
        indexes = [models.Index(fields=["loaded_at", "unloaded_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["location"], condition=Q(status="in_stock"), name="one_in_stock_pallet_per_location"
            ),
            models.UniqueConstraint(
                fields=["pallet_number"], condition=Q(status="in_stock"), name="unique_in_stock_pallet_number"
            ),
            models.UniqueConstraint(
                fields=["barcode"], condition=Q(status="in_stock"), name="unique_in_stock_barcode"
            ),
            models.CheckConstraint(condition=Q(quantity__gte=1), name="pallet_quantity_positive"),
            models.CheckConstraint(
                condition=Q(status="in_stock", unloaded_at__isnull=True)
                | Q(status="unloaded", unloaded_at__isnull=False),
                name="pallet_status_matches_unloaded_at",
            ),
        ]

    def __str__(self):
        return f"{self.pallet_number} @ {self.location_id}"


class Movement(models.Model):
    """Append-only audit log of shuttle operations."""

    class Kind(models.TextChoices):
        LOAD = "load", "Load"
        UNLOAD = "unload", "Unload"

    kind = models.CharField(max_length=16, choices=Kind.choices)
    pallet = models.ForeignKey(Pallet, on_delete=models.CASCADE, related_name="movements")
    from_location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    to_location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField()

    class Meta:
        ordering = ["-created_at", "-id"]


class Shuttle(models.Model):
    class Status(models.TextChoices):
        IDLE = "idle", "Idle"
        BUSY = "busy", "Busy"
        CHARGING = "charging", "Charging"
        MAINTENANCE = "maintenance", "Maintenance"
        OFFLINE = "offline", "Offline"

    # Statuses in which the shuttle refuses new operations.
    UNAVAILABLE = (Status.MAINTENANCE, Status.OFFLINE)

    identifier = models.CharField(max_length=32, unique=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.IDLE)
    battery_percent = models.PositiveSmallIntegerField(validators=[MinValueValidator(0), MaxValueValidator(100)])
    last_operation_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["identifier"]
        constraints = [
            models.CheckConstraint(condition=Q(battery_percent__lte=100), name="shuttle_battery_0_100"),
        ]

    def __str__(self):
        return self.identifier
