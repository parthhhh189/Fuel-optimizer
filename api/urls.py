from django.urls import path
from .views import RouteView, HealthView, StationsNearView

urlpatterns = [
    path('route/', RouteView.as_view(), name='route'),
    path('health/', HealthView.as_view(), name='health'),
    path('stations/nearby/', StationsNearView.as_view(), name='stations-nearby'),
]
