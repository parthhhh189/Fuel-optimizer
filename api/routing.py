import logging
import urllib.request
import urllib.parse
import urllib.error
import json

logger = logging.getLogger(__name__)

ORS_BASE = "https://api.openrouteservice.org"


class RoutingError(Exception):
    pass


class ORSClient:

    def __init__(self, api_key: str):
        self.api_key = api_key

    def geocode(self, location: str) -> tuple[float, float]:
        params = urllib.parse.urlencode({
            "text": location,
            "boundary.country": "US",
            "size": 1,
        })
        url = f"{ORS_BASE}/geocode/search?{params}"
        data = self._get(url)
        features = data.get("features", [])
        if not features:
            raise RoutingError(
                f"Could not geocode '{location}'. "
                "Please provide a specific US city name (e.g. 'Chicago, IL')."
            )
        coords = features[0]["geometry"]["coordinates"]
        label = features[0]["properties"].get("label", location)
        logger.info(f"Geocoded '{location}' → {label} ({coords[1]:.4f}, {coords[0]:.4f})")
        return (coords[1], coords[0])

    def get_route(
        self,
        start_latlon: tuple[float, float],
        end_latlon: tuple[float, float],
    ) -> dict:
        url = f"{ORS_BASE}/v2/directions/driving-car/geojson"
        payload = {
            "coordinates": [
                [start_latlon[1], start_latlon[0]],
                [end_latlon[1], end_latlon[0]],
            ],
            "instructions": False,
            "geometry_simplify": False,
        }
        data = self._post(url, payload)
        try:
            feature = data["features"][0]
            props = feature["properties"]["summary"]
            distance_m = props["distance"]
            duration_s = props["duration"]
            coords = feature["geometry"]["coordinates"]
            bbox = data.get("bbox", [])
        except (KeyError, IndexError) as e:
            raise RoutingError(f"Unexpected ORS response format: {e}")

        polyline = [[c[1], c[0]] for c in coords]
        distance_miles = distance_m * 0.000621371
        logger.info(f"Route: {distance_miles:.1f} miles, {len(polyline)} points")

        return {
            "distance_miles": distance_miles,
            "duration_seconds": duration_s,
            "polyline": polyline,
            "bbox": bbox,
        }

    def _get(self, url: str) -> dict:
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "Authorization": self.api_key,
                "User-Agent": "FuelOptimizer/1.0",
            },
        )
        return self._execute(req)

    def _post(self, url: str, payload: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": self.api_key,
                "User-Agent": "FuelOptimizer/1.0",
            },
            method="POST",
        )
        return self._execute(req)

    def _execute(self, req: urllib.request.Request) -> dict:
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                raw = response.read()
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            logger.error(f"ORS HTTP {e.code}: {body}")
            if e.code == 401:
                raise RoutingError(
                    "Invalid ORS API key. Set ORS_API_KEY environment variable. "
                    "Get a free key at https://openrouteservice.org/dev/#/signup"
                )
            elif e.code == 429:
                raise RoutingError("ORS rate limit reached. Please try again.")
            else:
                raise RoutingError(f"Routing API error ({e.code}): {body[:200]}")
        except urllib.error.URLError as e:
            raise RoutingError(f"Network error: {e.reason}")
        except json.JSONDecodeError as e:
            raise RoutingError(f"Invalid JSON from routing API: {e}")