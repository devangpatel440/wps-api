import re

from rest_framework import serializers

from .models import MAX_QUANTITY, Location, Movement, Pallet, Shuttle

PALLET_NUMBER_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,31}$")
BARCODE_RE = re.compile(r"^[A-Za-z0-9-]{4,64}$")


def _username(user):
    return user.username if user else None


class PalletSerializer(serializers.ModelSerializer):
    location = serializers.CharField(source="location.code")
    loaded_by = serializers.SerializerMethodField()
    unloaded_by = serializers.SerializerMethodField()

    class Meta:
        model = Pallet
        fields = [
            "id",
            "pallet_number",
            "barcode",
            "item_name",
            "quantity",
            "location",
            "status",
            "loaded_at",
            "loaded_by",
            "unloaded_at",
            "unloaded_by",
        ]

    def get_loaded_by(self, obj):
        return _username(obj.loaded_by)

    def get_unloaded_by(self, obj):
        return _username(obj.unloaded_by)


class MovementSerializer(serializers.ModelSerializer):
    pallet_number = serializers.CharField(source="pallet.pallet_number")
    pallet_id = serializers.IntegerField(source="pallet.id")
    from_location = serializers.CharField(source="from_location.code")
    to_location = serializers.CharField(source="to_location.code")
    performed_by = serializers.SerializerMethodField()

    class Meta:
        model = Movement
        fields = ["id", "kind", "pallet_id", "pallet_number", "from_location", "to_location", "performed_by", "created_at"]

    def get_performed_by(self, obj):
        return _username(obj.performed_by)


class PalletDetailSerializer(PalletSerializer):
    movements = MovementSerializer(many=True, read_only=True)

    class Meta(PalletSerializer.Meta):
        fields = PalletSerializer.Meta.fields + ["movements"]


class LocationSerializer(serializers.ModelSerializer):
    occupied = serializers.SerializerMethodField()
    pallet = serializers.SerializerMethodField()

    class Meta:
        model = Location
        fields = ["code", "column", "row", "kind", "occupied", "pallet"]

    def _pallet(self, obj):
        return self.context["in_stock"].get(obj.id)

    def get_occupied(self, obj):
        return self._pallet(obj) is not None

    def get_pallet(self, obj):
        pallet = self._pallet(obj)
        return PalletSerializer(pallet).data if pallet else None


class ShuttleSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display")
    available = serializers.SerializerMethodField()

    class Meta:
        model = Shuttle
        fields = ["id", "identifier", "status", "status_label", "battery_percent", "available", "last_operation_at", "updated_at"]

    def get_available(self, obj):
        return obj.status not in Shuttle.UNAVAILABLE


class LoadSerializer(serializers.Serializer):
    pallet_number = serializers.CharField(max_length=32)
    barcode = serializers.CharField(max_length=64)
    item_name = serializers.CharField(max_length=120)
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_QUANTITY)
    destination = serializers.CharField(max_length=2)

    def validate_pallet_number(self, value):
        value = value.strip().upper()
        if not PALLET_NUMBER_RE.match(value):
            raise serializers.ValidationError(
                "Use 1-32 letters, digits, hyphens or underscores, starting with a letter or digit."
            )
        return value

    def validate_barcode(self, value):
        value = value.strip()
        if not BARCODE_RE.match(value):
            raise serializers.ValidationError("Use 4-64 letters, digits or hyphens.")
        return value

    def validate_item_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("Item name is required.")
        return value

    def validate_destination(self, value):
        return value.strip().upper()


class UnloadSerializer(serializers.Serializer):
    location = serializers.CharField(max_length=2)
    pallet_id = serializers.IntegerField(required=False, min_value=1)
