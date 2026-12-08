import math
from dataclasses import dataclass, field
from typing import List, Optional
import requests
from django.conf import settings
from django.utils import timezone
from core.adapters.base import BaseAdapter


@dataclass
class RouteEstimate:
    distance_km: float
    eta_minutes: Optional[int]
    eta_source: str
    is_road_eta: bool
    is_straight_line_fallback: bool
    provider: str
    computed_at: str
    geometry: List[List[float]] = field(default_factory=list)  # [[lat, lon], ...]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def straight_line_fallback(lat1: float, lon1: float, lat2: float, lon2: float) -> RouteEstimate:
    """
    Fallback when routing provider is unavailable.
    SRS 9.5 & 15.3: Never call straight-line distance road ETA!
    """
    dist = round(haversine_km(lat1, lon1, lat2, lon2), 2)
    return RouteEstimate(
        distance_km=dist,
        eta_minutes=None,
        eta_source="STRAIGHT_LINE_FALLBACK",
        is_road_eta=False,
        is_straight_line_fallback=True,
        provider="haversine_fallback",
        computed_at=timezone.now().isoformat(),
        geometry=[[lat1, lon1], [lat2, lon2]],
    )


class SimulatedRoutingAdapter(BaseAdapter):
    """Deterministic simulated road routing adapter for local/demo MVP."""

    name = "simulated_router"
    mode = "simulated"

    def route(self, lat1: float, lon1: float, lat2: float, lon2: float) -> RouteEstimate:
        straight = haversine_km(lat1, lon1, lat2, lon2)
        road_km = round(max(0.5, straight * 1.28), 2)
        eta_min = max(2, int(round((road_km / 28.0) * 60)))
        # Build a 5-point curved route geometry for Leaflet visualization
        mid_lat = (lat1 + lat2) / 2 + 0.0025
        mid_lon = (lon1 + lon2) / 2 - 0.0025
        geometry = [
            [lat1, lon1],
            [(lat1 + mid_lat) / 2, (lon1 + mid_lon) / 2],
            [mid_lat, mid_lon],
            [(mid_lat + lat2) / 2, (mid_lon + lon2) / 2],
            [lat2, lon2],
        ]
        return RouteEstimate(
            distance_km=road_km,
            eta_minutes=eta_min,
            eta_source="SIMULATED_ROAD_ETA",
            is_road_eta=True,
            is_straight_line_fallback=False,
            provider=self.name,
            computed_at=timezone.now().isoformat(),
            geometry=geometry,
        )


class OSRMRoutingAdapter(BaseAdapter):
    """OpenStreetMap OSRM routing adapter with straight-line fallback on failure."""

    name = "osrm"
    mode = "external"

    def route(self, lat1: float, lon1: float, lat2: float, lon2: float) -> RouteEstimate:
        base_url = settings.SAHAYAK_SETU.get("OSRM_BASE_URL", "https://router.project-osrm.org")
        url = f"{base_url}/route/v1/driving/{lon1},{lat1};{lon2},{lat2}?overview=full&geometries=geojson"
        try:
            def _call():
                resp = requests.get(url, timeout=self.timeout_seconds)
                resp.raise_for_status()
                return resp.json()

            data = self.execute_with_retry(_call)
            routes = data.get("routes") or []
            if not routes:
                return straight_line_fallback(lat1, lon1, lat2, lon2)
            r0 = routes[0]
            dist_km = round(r0["distance"] / 1000.0, 2)
            eta_min = max(1, int(round(r0["duration"] / 60.0)))
            coords = [[c[1], c[0]] for c in r0.get("geometry", {}).get("coordinates", [])]
            return RouteEstimate(
                distance_km=dist_km,
                eta_minutes=eta_min,
                eta_source="OSRM_ROAD_ETA",
                is_road_eta=True,
                is_straight_line_fallback=False,
                provider="osrm",
                computed_at=timezone.now().isoformat(),
                geometry=coords or [[lat1, lon1], [lat2, lon2]],
            )
        except Exception:
            return straight_line_fallback(lat1, lon1, lat2, lon2)


def get_maps_adapter():
    adapter_name = settings.SAHAYAK_SETU.get("MAPS_ADAPTER", "simulated").lower()
    if adapter_name == "osrm":
        return OSRMRoutingAdapter()
    if adapter_name == "unavailable":
        class UnavailableAdapter(BaseAdapter):
            name = "unavailable"
            def route(self, lat1, lon1, lat2, lon2):
                self.healthy = False
                self.last_error = "Routing provider unavailable"
                return straight_line_fallback(lat1, lon1, lat2, lon2)
        return UnavailableAdapter()
    return SimulatedRoutingAdapter()
