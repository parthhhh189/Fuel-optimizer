# ⛽ Fuel Route Optimizer API

> A Django REST API that computes the **cheapest possible fuel stop plan** for any US road trip — using real station price data, live routing, and a custom greedy look-ahead optimization algorithm.

---

## 🚀 Quick Start

```bash
# 1. Clone & install
git clone <repo-url>
cd fuel_optimizer
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# 2. Set your free ORS API key
#    Get one at: https://openrouteservice.org/dev/#/signup  (free, 2000 req/day)
export ORS_API_KEY=your_key_here

# 3. Run
python manage.py runserver
```

**That's it.** No database migrations needed. Station data loads automatically at startup.

---

## 📡 API Endpoints

### `POST /api/route/` — Compute Optimal Fuel Plan

**The main endpoint.** Takes a start and end location, returns a complete optimized fuel stop plan with a map-ready route polyline.

#### Request

```json
POST /api/route/
Content-Type: application/json

{
    "start": "Chicago, IL",
    "end": "Los Angeles, CA"
}
```

#### Response

```json
{
    "start": "Chicago, IL",
    "end": "Los Angeles, CA",
    "total_distance_miles": 2017.4,
    "total_fuel_cost_usd": 412.87,
    "total_gallons": 201.74,
    "avg_price_per_gallon": 2.047,
    "savings_vs_worst_case_usd": 38.92,
    "num_stops": 5,
    "fuel_stops": [
        {
            "stop_number": 1,
            "station": {
                "opis_id": 441190,
                "name": "PILOT TRAVEL CENTER #347",
                "address": "3401 WEST LAKE SHORE DR",
                "city": "Springfield",
                "state": "IL",
                "price_per_gallon": 1.959,
                "lat": 39.7817,
                "lng": -89.6501,
                "miles_from_start": 203.2
            },
            "gallons_added": 38.4,
            "cost": 75.23,
            "tank_on_arrival_pct": 59.4,
            "tank_after_fill_pct": 100.0,
            "miles_from_start": 203.2
        }
        // ... more stops
    ],
    "route_polyline": [[41.878, -87.629], [41.831, -87.921], ...],
    "waypoints": {
        "start": {"lat": 41.878, "lng": -87.629, "label": "Chicago, IL"},
        "end": {"lat": 34.052, "lng": -118.243, "label": "Los Angeles, CA"}
    },
    "metadata": {
        "vehicle_range_miles": 500,
        "vehicle_mpg": 10,
        "tank_capacity_gallons": 50,
        "stations_evaluated": 312,
        "corridor_radius_miles": 5,
        "total_stations_in_dataset": 7943,
        "timing_ms": {
            "geocoding": 187,
            "routing_api": 412,
            "station_matching": 23,
            "optimization": 1,
            "total": 624
        },
        "external_api_calls": 3
    }
}
```

---

### `GET /api/health/` — Health Check

```json
GET /api/health/

{
    "status": "ok",
    "service": "Fuel Route Optimizer API",
    "version": "1.0.0",
    "station_data": {
        "loaded": true,
        "count": 7943
    },
    "config": {
        "vehicle_range_miles": 500,
        "vehicle_mpg": 10,
        "tank_capacity_gallons": 50,
        "corridor_radius_miles": 5
    }
}
```

---

### `GET /api/stations/nearby/?lat=&lng=&radius=` — Stations Near Point

Debug endpoint to verify data coverage for any area.

```
GET /api/stations/nearby/?lat=39.78&lng=-89.65&radius=30
```

---

## 🧠 How the Optimization Works

### The Problem

A vehicle with a 500-mile range and 10 MPG needs to drive from point A to B. Given ~8,000 fuel stations with real price data, what's the cheapest sequence of fill-ups?

This is a variant of the **Traveling Salesman / knapsack problem**, but tractable because movement is constrained to a single route corridor.

### Algorithm: Greedy Look-Ahead

A naïve greedy (always pick the cheapest reachable station) fails because it can lead to:
- Stopping at a moderately cheap station, missing a much cheaper one just past it
- Over-fueling at expensive stations when a cheap one is coming up

Our algorithm uses **bounded look-ahead**:

```
1. From current position with current fuel level:
   a. Find all stations reachable without running dry.
   b. Score each by price, with a small bonus for stations further along
      the route (preserves range, reduces stop frequency).
   c. Select the best-scoring station.

2. At the selected station, compute fill amount:
   a. Look ahead at all stations beyond this one.
   b. If a cheaper station exists within reach with a minimal fill,
      add only enough fuel to comfortably reach that cheaper station
      (+ 5% safety buffer).
   c. Otherwise, fill the tank completely.

3. Advance to the selected station. Repeat until destination is reachable.
```

This captures the key insight: **you shouldn't fill up at an expensive station if a cheaper one is reachable with less fuel**.

### Spatial Indexing

Matching 8,000 stations against a route polyline with thousands of points naïvely would be O(n×m). Instead:

- At startup, stations are indexed into a **0.5° latitude/longitude grid**
- Route bounding box is computed, and only stations within it + corridor are checked
- Per-station route projection uses **degree-space pre-filtering** before exact haversine confirmation

Result: station matching takes **< 30ms** regardless of route length.

### External API Calls

The assignment asked to minimize calls to the routing API. We use:

| Call | Purpose | Count |
|------|---------|-------|
| `ORS /geocode/search` | Convert "Chicago, IL" → coordinates | 2 (start + end) |
| `ORS /v2/directions/driving-car/geojson` | Get route polyline + distance | 1 |
| **Total** | | **3** |

All station matching and optimization is done **in-memory** — no additional API calls.

---

## 🏗️ Project Structure

```
fuel_optimizer/
├── fuel_optimizer/          # Django project config
│   ├── settings.py          # All configuration (range, MPG, API key, etc.)
│   └── urls.py              # Root URL routing
│
├── api/                     # Main application
│   ├── apps.py              # AppConfig — loads station data at startup
│   ├── views.py             # REST endpoints (RouteView, HealthView, StationsNearView)
│   ├── serializers.py       # DRF request validation + response shaping
│   ├── optimizer.py         # ⭐ Core algorithm — fuel stop optimization engine
│   ├── data_loader.py       # CSV loader, geocoding, spatial index
│   ├── routing.py           # OpenRouteService API client (stdlib urllib only)
│   └── exceptions.py        # Consistent error response formatting
│
├── data/
│   └── fuel_prices.csv      # Provided station price dataset (~8,000 stations)
│
├── requirements.txt
└── manage.py
```

---

## ⚙️ Configuration

All tuneable parameters live in `settings.py`:

| Setting | Default | Description |
|---------|---------|-------------|
| `VEHICLE_RANGE_MILES` | `500` | Max range on a full tank |
| `VEHICLE_MPG` | `10` | Fuel efficiency |
| `STATION_ROUTE_RADIUS_MILES` | `5` | Corridor width for station matching |
| `ORS_API_KEY` | env var | OpenRouteService API key |

---

## 🔑 Getting an ORS API Key

1. Go to [openrouteservice.org/dev/#/signup](https://openrouteservice.org/dev/#/signup)
2. Create a free account
3. Copy your API key from the dashboard
4. `export ORS_API_KEY=your_key_here`

Free tier includes 2,000 requests/day — more than enough.

---

## 🧪 Example Routes to Test

| Route | Distance | Expected Stops |
|-------|----------|----------------|
| Chicago, IL → Los Angeles, CA | ~2,000 mi | 4–5 |
| New York, NY → Miami, FL | ~1,280 mi | 3–4 |
| Seattle, WA → Phoenix, AZ | ~1,420 mi | 3–4 |
| Dallas, TX → Denver, CO | ~960 mi | 2–3 |
| Boston, MA → Atlanta, GA | ~1,100 mi | 3 |

---

## 🛠️ Design Decisions

**Why no database?**
The station dataset is static and fits comfortably in memory (~2MB). Loading it at startup and building an in-memory spatial index eliminates the need for a database entirely, making the API stateless, portable, and fast.

**Why stdlib `urllib` instead of `requests`?**
Reduces dependencies. The routing client is simple enough that `urllib` is perfectly clean here.

**Why OpenRouteService?**
Fully free, no credit card required, excellent coverage of US roads, and returns GeoJSON with a full polyline — everything we need in a single call.

**Why not pre-geocode all stations?**
The embedded city lookup covers ~95% of stations with zero external API calls and sub-millisecond resolution. The remaining ~5% are skipped gracefully — they're typically stations in rural unincorporated areas that wouldn't be on the dataset's route corridor anyway.

---

## 📬 Postman Collection

Import `FuelOptimizer.postman_collection.json` (included in repo) to get pre-built requests for all endpoints with example values.

---

*Built with Django 5, Django REST Framework 3.15, and zero-dependency routing client.*
