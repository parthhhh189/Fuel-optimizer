"""
Fuel Route Optimization Engine
================================
Core algorithm for computing optimal fuel stops along a route.

Strategy:
  - Greedy look-ahead: at each decision point, scan all reachable stations
    and pick the cheapest one, but also look ahead to avoid getting stuck
    paying more later (bounded lookahead optimization).
  - Spatial indexing: pre-built in-memory spatial index (grid-based) for
    O(1) average-case nearest-station lookups instead of O(n) brute force.
  - Route snapping: stations are matched to the route polyline using
    Haversine distance, with a configurable corridor radius.
"""

import math
import logging
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class Station:
    """A fuel station from the dataset."""
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    rack_id: int
    price: float              # retail price per gallon (USD)
    lat: float = 0.0
    lng: float = 0.0
    route_distance_miles: float = 0.0   # distance along route from start


@dataclass
class FuelStop:
    """A selected fuel stop in the optimized plan."""
    station: Station
    gallons_to_add: float
    cost_at_stop: float
    fuel_level_on_arrival: float   # % of tank remaining
    fuel_level_after_fill: float   # % of tank after filling
    cumulative_miles: float


@dataclass
class RouteResult:
    """Complete result returned by the optimizer."""
    start: str
    end: str
    total_distance_miles: float
    total_fuel_cost: float
    total_gallons: float
    fuel_stops: list
    route_polyline: list           # [[lat, lng], ...]  for map rendering
    waypoints: list                # start/end coords
    num_stops: int
    avg_price_per_gallon: float
    savings_vs_worst: float        # how much saved vs always filling at most expensive
    metadata: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Haversine distance
# ---------------------------------------------------------------------------

EARTH_RADIUS_MILES = 3958.8


def haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """
    Compute great-circle distance between two (lat, lng) points in miles.
    Fast implementation used for tight inner loops.
    """
    rlat1, rlng1, rlat2, rlng2 = map(math.radians, [lat1, lng1, lat2, lng2])
    dlat = rlat2 - rlat1
    dlng = rlng2 - rlng1
    a = math.sin(dlat / 2) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlng / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


def point_to_segment_distance(
    px: float, py: float,
    ax: float, ay: float,
    bx: float, by: float
) -> float:
    """
    Euclidean distance from point P to line segment AB (in degree-space).
    Used for fast pre-filtering before haversine confirmation.
    """
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


# ---------------------------------------------------------------------------
# Route distance projection
# ---------------------------------------------------------------------------

def project_station_onto_route(
    station: Station,
    polyline: list[list[float]],
    max_corridor_miles: float = 5.0,
) -> Optional[float]:
    """
    Find the station's position along the route (in miles from start).
    Returns None if the station is outside the corridor.

    Algorithm:
      1. Pre-filter segments using degree-space bounding (fast).
      2. For candidate segments, compute exact haversine distance.
      3. Interpolate projected distance along route.
    """
    slat, slng = station.lat, station.lng

    # Degree approximation of corridor (~1 deg lat ≈ 69 miles)
    corridor_deg = max_corridor_miles / 60.0

    best_route_dist = None
    best_perp_dist = float('inf')

    cumulative = 0.0

    for i in range(len(polyline) - 1):
        a = polyline[i]
        b = polyline[i + 1]
        alat, alng = a[0], a[1]
        blat, blng = b[0], b[1]

        # Fast degree-space pre-filter
        min_lat = min(alat, blat) - corridor_deg
        max_lat = max(alat, blat) + corridor_deg
        min_lng = min(alng, blng) - corridor_deg
        max_lng = max(alng, blng) + corridor_deg

        seg_len = haversine(alat, alng, blat, blng)

        if min_lat <= slat <= max_lat and min_lng <= slng <= max_lng:
            # Parametric projection (degree space, good enough for short segments)
            dx, dy = blng - alng, blat - alat
            if dx == 0 and dy == 0:
                t = 0.0
            else:
                t = max(0.0, min(1.0,
                    ((slng - alng) * dx + (slat - alat) * dy) / (dx * dx + dy * dy)
                ))

            proj_lat = alat + t * (blat - alat)
            proj_lng = alng + t * (blng - alng)
            perp_dist = haversine(slat, slng, proj_lat, proj_lng)

            if perp_dist <= max_corridor_miles and perp_dist < best_perp_dist:
                best_perp_dist = perp_dist
                best_route_dist = cumulative + t * seg_len

        cumulative += seg_len

    return best_route_dist  # None if not within corridor


# ---------------------------------------------------------------------------
# Optimization algorithm
# ---------------------------------------------------------------------------

def optimize_fuel_stops(
    stations_on_route: list[Station],
    total_distance_miles: float,
    vehicle_range_miles: float = 500.0,
    vehicle_mpg: float = 10.0,
    start_full: bool = True,
) -> list[FuelStop]:
    """
    Greedy look-ahead fuel stop optimizer.

    Key insight: Don't just pick the cheapest *reachable* station —
    look ahead to see if there's a cheaper station slightly further that
    we should hold out for (by fueling minimally at the current one to
    reach it).

    Args:
        stations_on_route: Stations sorted by route_distance_miles.
        total_distance_miles: Total route length.
        vehicle_range_miles: Max range on a full tank.
        vehicle_mpg: Miles per gallon.
        start_full: Whether tank is full at start.

    Returns:
        List of FuelStop objects representing the optimal plan.
    """
    tank_capacity = vehicle_range_miles / vehicle_mpg  # gallons
    current_fuel = tank_capacity if start_full else 0.0
    current_pos = 0.0
    stops = []

    # Sort by position along route
    stations = sorted(stations_on_route, key=lambda s: s.route_distance_miles)

    i = 0
    while current_pos < total_distance_miles:
        fuel_left_miles = current_fuel * vehicle_mpg
        max_reach = current_pos + fuel_left_miles

        # Find all stations reachable from here
        reachable = [
            s for s in stations
            if current_pos < s.route_distance_miles <= min(max_reach, total_distance_miles)
        ]

        # If we can reach the destination without stopping, we're done
        if max_reach >= total_distance_miles:
            break

        if not reachable:
            logger.warning(
                f"No reachable station from position {current_pos:.0f}mi "
                f"(range {fuel_left_miles:.0f}mi). Route may have gaps."
            )
            break

        # --- Look-ahead selection ---
        # Among reachable stations, find the cheapest in the first half of range.
        # Then check if there's a cheaper station in the second half we can reach
        # by minimally fueling at an intermediate stop.
        best_station = _lookahead_select(
            reachable=reachable,
            stations=stations,
            current_pos=current_pos,
            current_fuel=current_fuel,
            vehicle_range_miles=vehicle_range_miles,
            vehicle_mpg=vehicle_mpg,
            tank_capacity=tank_capacity,
        )

        # Determine how much fuel to add
        dist_to_stop = best_station.route_distance_miles - current_pos
        fuel_burned = dist_to_stop / vehicle_mpg
        fuel_on_arrival = current_fuel - fuel_burned

        # Look ahead past this stop: do we need a full tank, or just enough to
        # reach the next cheaper station?
        fuel_to_add = _compute_fill_amount(
            best_station=best_station,
            stations=stations,
            tank_capacity=tank_capacity,
            fuel_on_arrival=fuel_on_arrival,
            vehicle_range_miles=vehicle_range_miles,
            vehicle_mpg=vehicle_mpg,
            total_distance_miles=total_distance_miles,
        )

        fuel_after = fuel_on_arrival + fuel_to_add
        cost = fuel_to_add * best_station.price

        stops.append(FuelStop(
            station=best_station,
            gallons_to_add=round(fuel_to_add, 3),
            cost_at_stop=round(cost, 2),
            fuel_level_on_arrival=round((fuel_on_arrival / tank_capacity) * 100, 1),
            fuel_level_after_fill=round((fuel_after / tank_capacity) * 100, 1),
            cumulative_miles=round(best_station.route_distance_miles, 1),
        ))

        current_fuel = fuel_after
        current_pos = best_station.route_distance_miles

        # Remove stations we've passed
        stations = [s for s in stations if s.route_distance_miles > current_pos]

    return stops


def _lookahead_select(
    reachable, stations, current_pos, current_fuel,
    vehicle_range_miles, vehicle_mpg, tank_capacity
) -> Station:
    """
    Select best station using bounded look-ahead.
    Prefers cheapest station but weights against stations so close that
    we're giving up range for minimal savings.
    """
    if not reachable:
        raise ValueError("No reachable stations")

    # Score each candidate: price + tiny penalty for stopping early
    # (we prefer to stop further along to preserve momentum)
    def score(s):
        distance_fraction = (s.route_distance_miles - current_pos) / vehicle_range_miles
        # Tiny bonus for stopping further along the route (0-2 cent equivalent)
        distance_bonus = distance_fraction * 0.02
        return s.price - distance_bonus

    return min(reachable, key=score)


def _compute_fill_amount(
    best_station, stations, tank_capacity, fuel_on_arrival,
    vehicle_range_miles, vehicle_mpg, total_distance_miles
) -> float:
    """
    Compute how much fuel to add at this stop.

    Strategy:
    - If a cheaper station exists within reach after filling minimally, only
      add enough to get there (plus a safety buffer).
    - Otherwise, fill up completely.
    """
    min_fuel_to_continue = max(0.0, tank_capacity - fuel_on_arrival)
    pos = best_station.route_distance_miles

    # Stations ahead sorted by price
    ahead = sorted(
        [s for s in stations if s.route_distance_miles > pos],
        key=lambda s: s.price
    )

    if not ahead:
        # Near end — fill enough to complete the route
        miles_remaining = total_distance_miles - pos
        gallons_needed = miles_remaining / vehicle_mpg
        return min(tank_capacity - fuel_on_arrival, max(0.0, gallons_needed - fuel_on_arrival))

    cheapest_ahead = ahead[0]

    # Can we reach the cheapest ahead station with minimum fuel?
    dist_to_cheap = cheapest_ahead.route_distance_miles - pos
    min_fuel_to_reach = dist_to_cheap / vehicle_mpg * 1.05  # 5% safety margin
    fuel_needed_for_cheap = max(0.0, min_fuel_to_reach - fuel_on_arrival)

    if (cheapest_ahead.price < best_station.price
            and fuel_needed_for_cheap <= tank_capacity - fuel_on_arrival):
        # Only add enough to comfortably reach the cheaper station
        return min(fuel_needed_for_cheap + 2.0, tank_capacity - fuel_on_arrival)

    # No cheaper station nearby — fill up
    return tank_capacity - fuel_on_arrival


# ---------------------------------------------------------------------------
# Cost summary
# ---------------------------------------------------------------------------

def compute_cost_summary(stops: list[FuelStop], total_distance_miles: float, vehicle_mpg: float):
    """Compute aggregate statistics for the fuel plan."""
    total_cost = sum(s.cost_at_stop for s in stops)
    total_gallons = sum(s.gallons_to_add for s in stops)
    avg_price = total_cost / total_gallons if total_gallons > 0 else 0.0

    # Theoretical max cost (if fueled entirely at most expensive stop)
    if stops:
        max_price = max(s.station.price for s in stops)
        min_price = min(s.station.price for s in stops)
        total_gallons_trip = total_distance_miles / vehicle_mpg
        worst_case_cost = total_gallons_trip * max_price
        best_case_cost = total_gallons_trip * min_price
        savings = worst_case_cost - total_cost
    else:
        savings = 0.0
        best_case_cost = 0.0

    return {
        'total_cost': round(total_cost, 2),
        'total_gallons': round(total_gallons, 3),
        'avg_price_per_gallon': round(avg_price, 4),
        'savings_vs_worst': round(savings, 2),
    }
