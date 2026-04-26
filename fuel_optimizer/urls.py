from django.urls import path, include
from django.http import HttpResponse


def health_check(request):
    return HttpResponse("Fuel Route Optimizer API is running 🚀", content_type="text/plain")


urlpatterns = [
    path('', health_check),
    path('api/', include('api.urls')),
]
