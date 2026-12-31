import json
import logging
import math
from datetime import UTC, datetime, timedelta

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .providers import ProviderError, fetch_forecasts, forecast_hour, geocode, get_routes, sample_checkpoints
from .risk import RISK_NAMES, classify_weather, recommend, summarize

logger = logging.getLogger(__name__)


@require_GET
def health(request):
    return JsonResponse({"status": "ok"})


def validate_request(data):
    if not isinstance(data, dict):
        raise ValueError("Request must be a JSON object.")
    for field in ("origin", "destination"):
        if not isinstance(data.get(field), str) or not 2 <= len(data[field].strip()) <= 200:
            raise ValueError(f"Enter a valid {field} (2–200 characters).")
    if (
        isinstance(data.get("load_lb"), bool)
        or not isinstance(data.get("load_lb"), (int, float))
        or not math.isfinite(data["load_lb"])
        or not 0 <= data["load_lb"] <= 200000
    ):
        raise ValueError("Load weight must be a number between 0 and 200,000 lb.")
    if isinstance(data.get("spacing_miles"), bool) or data.get("spacing_miles") not in (10, 25, 50):
        raise ValueError("Checkpoint spacing must be 10, 25 or 50 miles.")
    try:
        departure = datetime.fromisoformat(data["departure"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, TypeError, ValueError) as error:
        raise ValueError("Enter a valid ISO departure date/time with a timezone offset.") from error
    if departure.tzinfo is None:
        raise ValueError("Departure time must include a timezone offset.")
    departure = departure.astimezone(UTC)
    now = datetime.now(UTC)
    if not now - timedelta(minutes=5) <= departure <= now + timedelta(days=7):
        raise ValueError("Departure must be now or within the next 7 days for forecast coverage.")
    return departure


def build_plan(data):
    departure = validate_request(data)
    origin = geocode(data["origin"].strip())
    destination = geocode(data["destination"].strip())
    raw_routes = get_routes(origin["coordinates"], destination["coordinates"])
    routes = []
    for index, raw in enumerate(raw_routes):
        checkpoints = sample_checkpoints(raw, data["spacing_miles"], departure)
        routes.append({
            "id": index + 1, "name": f"Route {index + 1}", "geometry": raw["geometry"],
            "via_detour": raw.get("via_detour", False), "checkpoints": checkpoints,
        })
    points = list(dict.fromkeys(
        tuple(checkpoint["coordinates"])
        for route in routes for checkpoint in route["checkpoints"]
    ))
    if len(points) > 600:
        raise ValueError("This trip has too many checkpoints. Choose 25/50-mile spacing or a shorter trip (maximum 600 unique checkpoints).")
    latest = max(
        departure + timedelta(hours=48),
        *(datetime.fromisoformat(route["checkpoints"][-1]["eta"]) for route in routes),
    )
    if latest > datetime.now(UTC) + timedelta(days=14):
        raise ValueError("This trip extends beyond the available weather forecast. Choose an earlier departure or a shorter trip.")
    forecasts = fetch_forecasts(points, departure, latest)

    def weather_at(point, moment):
        timestamp = int(forecast_hour(moment).timestamp())
        weather = forecasts.get(tuple(point), {}).get(timestamp)
        if weather is None:
            raise ProviderError(f"Weather is missing for a checkpoint at {forecast_hour(moment).isoformat()}. No recommendation can be made; try another departure or retry later.")
        risk = classify_weather(weather["wind_mph"], weather["rain_in"], weather["snow_in"], data["load_lb"])
        return {**weather, "risk": risk}

    # Heatmap frames: risk is classified from unrounded values; the numbers are
    # rounded only to keep the 49-frame payload small.
    corridor = []
    for point in points:
        frames = []
        for hour in range(49):
            weather = weather_at(point, departure + timedelta(hours=hour))
            frames.append({
                "risk": weather["risk"], "wind_mph": round(weather["wind_mph"], 1),
                "rain_in": round(weather["rain_in"], 3), "snow_in": round(weather["snow_in"], 3),
                "temperature_f": round(weather["temperature_f"]),
            })
        corridor.append({"coordinates": point, "forecast": frames})
    corridor_times = [forecast_hour(departure + timedelta(hours=hour)).isoformat() for hour in range(49)]
    for route in routes:
        for checkpoint in route["checkpoints"]:
            checkpoint.update(weather_at(checkpoint["coordinates"], datetime.fromisoformat(checkpoint["eta"])))
        last = route["checkpoints"][-1]
        duration = (datetime.fromisoformat(last["eta"]) - departure).total_seconds()
        route["summary"] = summarize(route["checkpoints"], last["mile"], duration)
    recommendation = recommend(routes)
    reason = (
        "Fewest Severe miles → fewest High miles → lowest distance-weighted average risk → "
        "shortest travel time. No Travel routes are excluded."
        if recommendation else
        "All routes contain No Travel conditions. No route is recommended; change departure or endpoints."
    )
    return {
        "origin": origin, "destination": destination, "departure": departure.isoformat(),
        "load_lb": data["load_lb"], "spacing_miles": data["spacing_miles"],
        "routes": routes, "corridor": corridor, "corridor_times": corridor_times,
        "risk_names": RISK_NAMES,
        "recommended_route_id": recommendation, "recommendation_reason": reason,
        "sources": {"routing": "OSRM / OpenStreetMap", "geocoding": "Photon / OpenStreetMap", "weather": "Open-Meteo"},
    }


@csrf_exempt
@require_POST
def plan(request):
    if request.content_type != "application/json":
        return JsonResponse({"error": "Content-Type must be application/json."}, status=415)
    if len(request.body) > 8192:
        return JsonResponse({"error": "Request is too large."}, status=400)
    try:
        data = json.loads(request.body)
        result = build_plan(data)
        return JsonResponse(result, json_dumps_params={"allow_nan": False})
    except (ValueError, UnicodeDecodeError) as error:
        return JsonResponse({"error": str(error)}, status=400)
    except ProviderError as error:
        return JsonResponse({"error": str(error)}, status=502)
    except (KeyError, TypeError, IndexError, OverflowError, AttributeError) as error:
        logger.exception("Invalid upstream routing response", exc_info=error)
        return JsonResponse({"error": "A data provider returned an unexpected response. Please retry or check the API configuration."}, status=502)
