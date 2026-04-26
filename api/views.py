import time
import logging
from django.conf import settings
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from .serializers import RouteRequestSerializer
from .routing import ORSClient, RoutingError
from .data_loader import station_store
from .optimizer import optimize_fuel_stops, compute_cost_summary, haversine

logger = logging.getLogger(__name__)


class RouteView(APIView):
    def post(self, request):
        t0 = time.perf_counter()

        serializer = RouteRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"error": True, "message": "Invalid request parameters.", "code": "VALIDATION_ERROR", "detail": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

        start_str = serializer.validated_data['start']
        end_str = serializer.validated_data['end']

        if not station_store.is_loaded:
            return Response({"error": True, "message": "Station data is still loading.", "code": "SERVICE_UNAVAILABLE"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        client = ORSClient(api_key=settings.ORS_API_KEY)

        try:
            t_geo = time.perf_counter()
            start_coords = client.geocode(start_str)
            end_coords = client.geocode(end_str)
            geo_ms = int((time.perf_counter() - t_geo) * 1000)
        except RoutingError as e:
            return Response({"error": True, "message": str(e), "code": "GEOCODING_ERROR"}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        try:
            t_route = time.perf_counter()
            route = client.get_route(start_coords, end_coords)
            route_ms = int((time.perf_counter() - t_route) * 1000)
        except RoutingError as e:
            return Response({"error": True, "message": str(e), "code": "ROUTING_ERROR"}, status=status.HTTP_502_BAD_GATEWAY)

        polyline = route['polyline']
        total_distance = route['distance_miles']

        t_stations = time.perf_counter()
        stations_on_route = station_store.find_stations_near_route(polyline=polyline, corridor_miles=settings.STATION_ROUTE_RADIUS_MILES)
        stations_ms = int((time.perf_counter() - t_stations) * 1000)

        if not stations_on_route:
            return Response({"error": True, "message": f"No fuel stations found within {settings.STATION_ROUTE_RADIUS_MILES} miles of the route.", "code": "NO_STATIONS_FOUND"}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        t_opt = time.perf_counter()
        fuel_stops = optimize_fuel_stops(stations_on_route=stations_on_route, total_distance_miles=total_distance, vehicle_range_miles=settings.VEHICLE_RANGE_MILES, vehicle_mpg=settings.VEHICLE_MPG, start_full=True)
        opt_ms = int((time.perf_counter() - t_opt) * 1000)

        summary = compute_cost_summary(fuel_stops, total_distance, settings.VEHICLE_MPG)

        stops_data = []
        for i, stop in enumerate(fuel_stops, 1):
            stops_data.append({
                'stop_number': i,
                'station': stop.station.__dict__,
                'gallons_to_add': stop.gallons_to_add,
                'cost_at_stop': stop.cost_at_stop,
                'fuel_level_on_arrival': stop.fuel_level_on_arrival,
                'fuel_level_after_fill': stop.fuel_level_after_fill,
                'cumulative_miles': stop.cumulative_miles,
            })

        total_elapsed_ms = int((time.perf_counter() - t0) * 1000)

        return Response({
            "start": start_str,
            "end": end_str,
            "total_distance_miles": round(total_distance, 1),
            "total_fuel_cost": summary['total_cost'],
            "total_gallons": summary['total_gallons'],
            "avg_price_per_gallon": summary['avg_price_per_gallon'],
            "savings_vs_worst": summary['savings_vs_worst'],
            "num_stops": len(fuel_stops),
            "fuel_stops": stops_data,
            "route_polyline": polyline,
            "waypoints": {
                "start": {"lat": start_coords[0], "lng": start_coords[1], "label": start_str},
                "end": {"lat": end_coords[0], "lng": end_coords[1], "label": end_str},
            },
            "metadata": {
                "vehicle_range_miles": settings.VEHICLE_RANGE_MILES,
                "vehicle_mpg": settings.VEHICLE_MPG,
                "tank_capacity_gallons": settings.TANK_CAPACITY_GALLONS,
                "stations_evaluated": len(stations_on_route),
                "corridor_radius_miles": settings.STATION_ROUTE_RADIUS_MILES,
                "total_stations_in_dataset": station_store.count,
                "timing_ms": {"geocoding": geo_ms, "routing_api": route_ms, "station_matching": stations_ms, "optimization": opt_ms, "total": total_elapsed_ms},
                "external_api_calls": 3,
                "route_duration_hours": round(route['duration_seconds'] / 3600, 2),
            },
        }, status=status.HTTP_200_OK)


class HealthView(APIView):
    def get(self, request):
        return Response({
            "status": "ok",
            "service": "Fuel Route Optimizer API",
            "version": "1.0.0",
            "station_data": {"loaded": station_store.is_loaded, "count": station_store.count},
            "config": {"vehicle_range_miles": settings.VEHICLE_RANGE_MILES, "vehicle_mpg": settings.VEHICLE_MPG, "tank_capacity_gallons": settings.TANK_CAPACITY_GALLONS, "corridor_radius_miles": settings.STATION_ROUTE_RADIUS_MILES},
        })


class StationsNearView(APIView):
    def get(self, request):
        try:
            lat = float(request.query_params.get('lat', ''))
            lng = float(request.query_params.get('lng', ''))
        except (ValueError, TypeError):
            return Response({"error": True, "message": "lat and lng query params are required."}, status=status.HTTP_400_BAD_REQUEST)

        radius = min(float(request.query_params.get('radius', 25)), 100)
        stations = station_store._spatial_index.query_radius(lat, lng, radius)
        stations_sorted = sorted(stations, key=lambda s: haversine(lat, lng, s.lat, s.lng))[:50]

        return Response({
            "query": {"lat": lat, "lng": lng, "radius_miles": radius},
            "count": len(stations_sorted),
            "stations": [{"name": s.name, "city": s.city, "state": s.state, "price_per_gallon": s.price, "lat": s.lat, "lng": s.lng, "distance_miles": round(haversine(lat, lng, s.lat, s.lng), 2)} for s in stations_sorted],
        })