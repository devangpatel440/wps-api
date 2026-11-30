from django.urls import path

from . import views

urlpatterns = [
    path("locations/", views.LocationListView.as_view(), name="locations"),
    path("pallets/", views.PalletListView.as_view(), name="pallets"),
    path("pallets/<int:pk>/", views.PalletDetailView.as_view(), name="pallet-detail"),
    path("operations/load/", views.LoadView.as_view(), name="load"),
    path("operations/unload/", views.UnloadView.as_view(), name="unload"),
    path("movements/", views.MovementListView.as_view(), name="movements"),
    path("shuttles/", views.ShuttleListView.as_view(), name="shuttles"),
    path("dashboard/", views.DashboardView.as_view(), name="dashboard"),
]
