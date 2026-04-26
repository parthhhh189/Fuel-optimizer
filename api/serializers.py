"""
Serializers
============
Request validation and response shaping using Django REST Framework.
"""

from rest_framework import serializers


# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------

class RouteRequestSerializer(serializers.Serializer):
    start = serializers.CharField(
        max_length=200,
        help_text="Starting location within the USA (e.g. 'Chicago, IL' or '123 Main St, Chicago IL')",
    )
    end = serializers.CharField(
        max_length=200,
        help_text="Destination location within the USA (e.g. 'Los Angeles, CA')",
    )

    def validate_start(self, value):
        v = value.strip()
        if len(v) < 3:
            raise serializers.ValidationError("Start location is too short.")
        return v

    def validate_end(self, value):
        v = value.strip()
        if len(v) < 3:
            raise serializers.ValidationError("End location is too short.")
        return v

    def validate(self, data):
        if data['start'].lower() == data['end'].lower():
            raise serializers.ValidationError("Start and end locations must be different.")
        return data


# ---------------------------------------------------------------------------
# Response — fuel stop
# ---------------------------------------------------------------------------

class StationSerializer(serializers.Serializer):
    opis_id = serializers.IntegerField()
    name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    price_per_gallon = serializers.FloatField(source='price')
    lat = serializers.FloatField()
    lng = serializers.FloatField()
    miles_from_start = serializers.FloatField(source='route_distance_miles')


class FuelStopSerializer(serializers.Serializer):
    stop_number = serializers.IntegerField()
    station = StationSerializer()
    gallons_added = serializers.FloatField(source='gallons_to_add')
    cost = serializers.FloatField(source='cost_at_stop')
    tank_on_arrival_pct = serializers.FloatField(source='fuel_level_on_arrival')
    tank_after_fill_pct = serializers.FloatField(source='fuel_level_after_fill')
    miles_from_start = serializers.FloatField(source='cumulative_miles')


# ---------------------------------------------------------------------------
# Response — full result
# ---------------------------------------------------------------------------

class RouteResultSerializer(serializers.Serializer):
    start = serializers.CharField()
    end = serializers.CharField()
    total_distance_miles = serializers.FloatField()
    total_fuel_cost_usd = serializers.FloatField(source='total_fuel_cost')
    total_gallons = serializers.FloatField()
    avg_price_per_gallon = serializers.FloatField()
    savings_vs_worst_case_usd = serializers.FloatField(source='savings_vs_worst')
    num_stops = serializers.IntegerField()
    fuel_stops = FuelStopSerializer(many=True)
    route_polyline = serializers.ListField(
        child=serializers.ListField(child=serializers.FloatField()),
        help_text="List of [lat, lng] points for map rendering",
    )
    waypoints = serializers.DictField(
        help_text="start_coords and end_coords as {lat, lng}"
    )
    metadata = serializers.DictField()
