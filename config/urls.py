from django.urls import include, path

from warehouse.views import HealthView

urlpatterns = [
    path("", HealthView.as_view(), name="root"),
    path("health/", HealthView.as_view(), name="health"),
    path("api/", include("accounts.urls")),
    path("api/", include("warehouse.urls")),
]
