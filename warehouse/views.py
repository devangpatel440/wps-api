from django.db import connection
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAuditorOrAdmin, IsTechnicianOrAdmin

from . import services
from .models import STORAGE_CAPACITY, Location, Movement, Pallet, Shuttle
from .serializers import (
    LoadSerializer,
    LocationSerializer,
    MovementSerializer,
    PalletDetailSerializer,
    PalletSerializer,
    ShuttleSerializer,
    UnloadSerializer,
)


def _int_param(request, name, default, maximum):
    try:
        return max(1, min(int(request.query_params.get(name, default)), maximum))
    except (TypeError, ValueError):
        return default


def _in_stock_by_location():
    pallets = Pallet.objects.filter(status=Pallet.Status.IN_STOCK).select_related("location", "loaded_by")
    return {p.location_id: p for p in pallets}


class HealthView(APIView):
    """Unauthenticated readiness check used by the evaluator and the host."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception:
            return Response({"status": "unavailable"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({"status": "ok", "time": timezone.now().isoformat()})


class LocationListView(APIView):
    def get(self, request):
        locations = Location.objects.all()
        data = LocationSerializer(locations, many=True, context={"in_stock": _in_stock_by_location()}).data
        occupied = sum(1 for loc in data if loc["occupied"])
        return Response(
            {
                "locations": data,
                "summary": {"capacity": STORAGE_CAPACITY, "occupied": occupied, "free": STORAGE_CAPACITY - occupied},
                "generated_at": timezone.now().isoformat(),
            }
        )


class PalletListView(APIView):
    def get(self, request):
        qs = Pallet.objects.select_related("location", "loaded_by", "unloaded_by")
        status_param = request.query_params.get("status", Pallet.Status.IN_STOCK)
        if status_param in Pallet.Status.values:
            qs = qs.filter(status=status_param)
        query = request.query_params.get("q", "").strip()
        if query:
            qs = qs.filter(
                Q(pallet_number__icontains=query)
                | Q(barcode__icontains=query)
                | Q(item_name__icontains=query)
                | Q(location__code__iexact=query)
            )
        limit = _int_param(request, "limit", 100, 500)
        return Response(PalletSerializer(qs[:limit], many=True).data)


class PalletDetailView(APIView):
    def get(self, request, pk):
        pallet = get_object_or_404(
            Pallet.objects.select_related("location", "loaded_by", "unloaded_by").prefetch_related(
                "movements__from_location", "movements__to_location", "movements__performed_by"
            ),
            pk=pk,
        )
        return Response(PalletDetailSerializer(pallet).data)


class LoadView(APIView):
    permission_classes = [IsTechnicianOrAdmin]

    def post(self, request):
        serializer = LoadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        pallet = services.load_pallet(user=request.user, **serializer.validated_data)
        return Response(PalletSerializer(pallet).data, status=status.HTTP_201_CREATED)


class UnloadView(APIView):
    permission_classes = [IsTechnicianOrAdmin]

    def post(self, request):
        serializer = UnloadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        pallet = services.unload_pallet(
            user=request.user,
            location_code=serializer.validated_data["location"],
            pallet_id=serializer.validated_data.get("pallet_id"),
        )
        return Response(PalletSerializer(pallet).data)


class MovementListView(APIView):
    def get(self, request):
        limit = _int_param(request, "limit", 20, 100)
        qs = Movement.objects.select_related("pallet", "from_location", "to_location", "performed_by")[:limit]
        return Response(MovementSerializer(qs, many=True).data)


class ShuttleListView(APIView):
    def get(self, request):
        return Response(ShuttleSerializer(Shuttle.objects.all(), many=True).data)


class DashboardView(APIView):
    permission_classes = [IsAuditorOrAdmin]

    def get(self, request):
        now = timezone.now()
        in_stock = Pallet.objects.filter(status=Pallet.Status.IN_STOCK)
        occupied = in_stock.count()
        totals = in_stock.aggregate(quantity=Sum("quantity"))
        items = (
            in_stock.values("item_name")
            .annotate(pallets=Count("id"), quantity=Sum("quantity"))
            .order_by("-pallets", "item_name")[:10]
        )
        by_column = {
            row["location__column"]: row["n"] for row in in_stock.values("location__column").annotate(n=Count("id"))
        }
        oldest = in_stock.select_related("location", "loaded_by").order_by("loaded_at")[:5]
        return Response(
            {
                "generated_at": now.isoformat(),
                "capacity": STORAGE_CAPACITY,
                "occupied": occupied,
                "free": STORAGE_CAPACITY - occupied,
                "occupancy_percent": round(occupied * 100 / STORAGE_CAPACITY, 1),
                "total_quantity": totals["quantity"] or 0,
                "history": services.occupancy_history(7, now),
                "items": list(items),
                "by_column": [
                    {
                        "column": col,
                        "occupied": by_column.get(col, 0),
                        "capacity": Location.objects.filter(column=col, kind=Location.Kind.STORAGE).count(),
                    }
                    for col in "ABCDE"
                ],
                "oldest_pallets": PalletSerializer(oldest, many=True).data,
            }
        )
