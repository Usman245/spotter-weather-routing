import hashlib
import json
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import requests
from django.conf import settings
from django.core.cache import cache

METERS_PER_MILE = 1609.344
logger = logging.getLogger(__name__)


class ProviderError(Exception):
    pass


class ProviderUnavailable(ProviderError):
    """The provider could not be reached (connection refused, DNS, timeout)."""


def get_json(provider, url, params):
    cache_key = hashlib.sha256((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    try:
        response = requests.get(
            url, params=params, timeout=(5, 40),
            headers={"User-Agent": "SpotterAssessment/1.0"},
        )
        response.raise_for_status()
        data = response.json()
    except requests.Timeout as error:
        raise ProviderUnavailable(f"{provider} timed out. Please try again.") from error
    except requests.ConnectionError as error:
        logger.warning("%s could not be reached: %s", provider, error)
        raise ProviderUnavailable(f"{provider} could not be reached. Please try again later.") from error
    except (requests.RequestException, ValueError) as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        logger.warning("%s request failed (status %s): %s", provider, status, error)
        raise ProviderError(f"{provider} is unavailable or rejected the request. Check API configuration, limits and connectivity.") from error
    cache.set(cache_key, data)
    return data


def geocode(query):
    pieces = query.split(",")
    if len(pieces) == 2:
        try:
            latitude, longitude = map(float, pieces)
        except ValueError:
            pass
        else:
            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                raise ValueError("Coordinates must be latitude, longitude within valid geographic bounds.")
            return {"name": query, "coordinates": [longitude, latitude]}
    try:
        return geocode_photon(query)
    except ProviderUnavailable:
        # Photon refuses connections from some cloud hosts; fall back to Open-Meteo.
        return geocode_open_meteo(query)


def geocode_photon(query):
    data = get_json(
        "Photon geocoding", f"{settings.PHOTON_URL.rstrip('/')}/api/",
        {"q": query, "limit": 1, "layer": "city"},
    )
    try:
        feature = data["features"][0]
        properties = feature["properties"]
        if properties.get("type") != "city":
            raise ProviderError("The geocoder did not return a city. Enter a city with its state/country, or latitude, longitude.")
        label = ", ".join(dict.fromkeys(
            str(properties[key])
            for key in ("name", "city", "state", "country")
            if properties.get(key)
        ))
        return {"name": label or query, "coordinates": feature["geometry"]["coordinates"]}
    except (KeyError, IndexError, TypeError) as error:
        raise ProviderError(f"No city found for '{query}'. Try a city with its state/country, or latitude, longitude.") from error



US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri",
    "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio",
    "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "DC": "District of Columbia",
}
COUNTRY_ALIASES = {"usa": "us", "united states of america": "us", "uk": "gb"}


def geocode_open_meteo(query):
    """Search by city name, then prefer the result matching the state/country after the commas."""
    name, *context = [piece.strip() for piece in query.split(",") if piece.strip()]
    data = get_json("Open-Meteo geocoding", settings.GEOCODING_URL, {
        "name": name, "count": 10, "language": "en", "format": "json",
    })
    wanted = set()
    for piece in context:
        wanted.add(piece.lower())
        wanted.add(COUNTRY_ALIASES.get(piece.lower(), piece.lower()))
        if piece.upper() in US_STATES:
            wanted.add(US_STATES[piece.upper()].lower())

    def score(result):
        fields = {str(result.get(key, "")).lower() for key in ("admin1", "country", "country_code")}
        return len(wanted & fields)

    places = [result for result in data.get("results") or [] if str(result.get("feature_code", "")).startswith("PPL")]
    if not places:
        raise ProviderError(f"No city found for '{query}'. Try a city with its state/country, or latitude, longitude.")
    best = max(places, key=score)  # max keeps the first (most relevant) result on ties
    label = ", ".join(dict.fromkeys(str(best[key]) for key in ("name", "admin1", "country") if best.get(key)))
    return {"name": label, "coordinates": [best["longitude"], best["latitude"]]}


def request_routes(coordinates, alternatives):
    locations = ";".join(f"{longitude},{latitude}" for longitude, latitude in coordinates)
    data = get_json("OSRM routing", f"{settings.OSRM_URL.rstrip('/')}/route/v1/driving/{locations}", {
        "alternatives": alternatives, "overview": "full", "geometries": "geojson",
        "annotations": "distance,duration", "steps": "false",
    })
    if (
        not isinstance(data, dict)
        or data.get("code") != "Ok"
        or not isinstance(data.get("routes"), list)
        or not data["routes"]
    ):
        raise ProviderError("OSRM could not find a drivable route between these locations.")
    return data["routes"]


def get_routes(origin, destination):
    if origin == destination:
        raise ValueError("Origin and destination must be different locations.")
    routes = request_routes([origin, destination], "3")
    unique = []
    signatures = set()

    def add_route(route):
        signature = tuple(tuple(point) for point in route["geometry"]["coordinates"])
        if signature not in signatures and route["distance"] > 0:
            signatures.add(signature)
            unique.append(route)

    for route in routes:
        add_route(route)
    if len(unique) < 3:
        longitude, latitude = [(start + end) / 2 for start, end in zip(origin, destination)]
        east = (destination[0] - origin[0]) * math.cos(math.radians(latitude))
        north = destination[1] - origin[1]
        length = math.hypot(east, north)
        if length > 0.001:
            offset = min(0.7, max(0.08, length * 0.15))
            for direction in (1, -1, 2, -2):
                waypoint = [
                    longitude - direction * north / length * offset / max(0.1, math.cos(math.radians(latitude))),
                    max(-85, min(85, latitude + direction * east / length * offset)),
                ]
                waypoint[0] = (waypoint[0] + 180) % 360 - 180
                try:
                    candidate = request_routes([origin, waypoint, destination], "false")[0]
                except ProviderError:
                    continue
                if candidate["distance"] <= routes[0]["distance"] * 2.5:
                    candidate["via_detour"] = True
                    add_route(candidate)
                if len(unique) >= 3:
                    break
    if len(unique) < 3:
        raise ProviderError(f"Only {len(unique)} distinct road routes could be found. Try farther-apart endpoints or another routing server; three routes are required.")
    return unique[:3]


def sample_checkpoints(route, spacing_miles, departure):
    coordinates = route["geometry"]["coordinates"]
    distances = [amount for leg in route["legs"] for amount in leg["annotation"]["distance"]]
    durations = [amount for leg in route["legs"] for amount in leg["annotation"]["duration"]]
    if len(distances) != len(coordinates) - 1 or len(durations) != len(distances):
        raise ProviderError("OSRM returned inconsistent road segment annotations; checkpoint ETAs cannot be calculated.")
    total = sum(distances)
    if total <= 0:
        raise ValueError("Origin and destination must be different road locations.")
    spacing_meters = spacing_miles * METERS_PER_MILE
    targets = [index * spacing_meters for index in range(math.ceil(total / spacing_meters))] + [total]
    checkpoints = []
    segment = 0
    covered = 0.0
    elapsed = 0.0
    for target in targets:
        while segment < len(distances) - 1 and covered + distances[segment] < target:
            covered += distances[segment]
            elapsed += durations[segment]
            segment += 1
        fraction = min(1, max(0, (target - covered) / distances[segment])) if distances[segment] else 1
        position = [start + (end - start) * fraction for start, end in zip(coordinates[segment], coordinates[segment + 1])]
        eta = departure + timedelta(seconds=elapsed + fraction * durations[segment])
        checkpoints.append({
            "id": len(checkpoints), "coordinates": position,
            "mile": target / METERS_PER_MILE, "eta": eta.isoformat(),
        })
    return checkpoints


def forecast_hour(moment):
    rounded = moment.replace(minute=0, second=0, microsecond=0)
    return rounded if rounded == moment else rounded + timedelta(hours=1)


def fetch_forecasts(coordinates, departure, latest):
    def fetch_batch(batch):
        params = {
            "latitude": ",".join(str(point[1]) for point in batch),
            "longitude": ",".join(str(point[0]) for point in batch),
            "hourly": "temperature_2m,wind_speed_10m,rain,showers,snowfall",
            "wind_speed_unit": "mph", "temperature_unit": "fahrenheit", "precipitation_unit": "mm",
            "timezone": "GMT", "timeformat": "unixtime",
            "start_date": departure.date().isoformat(), "end_date": forecast_hour(latest).date().isoformat(),
        }
        if settings.WEATHER_API_KEY:
            params["apikey"] = settings.WEATHER_API_KEY
        data = get_json("Open-Meteo weather", settings.WEATHER_URL, params)
        responses = data if isinstance(data, list) else [data]
        if len(responses) != len(batch):
            raise ProviderError("Open-Meteo returned an incomplete set of checkpoint forecasts.")
        results = {}
        for point, response in zip(batch, responses):
            try:
                hourly = response["hourly"]
                units = response["hourly_units"]
                if (
                    units["wind_speed_10m"] not in ("mp/h", "mph")
                    or units["rain"] != "mm"
                    or units["showers"] != "mm"
                    or units["snowfall"] != "cm"
                    or units["temperature_2m"] != "°F"
                ):
                    raise ProviderError("Open-Meteo returned unexpected units; risk calculation was stopped.")
                times = hourly["time"]
                fields = ("wind_speed_10m", "rain", "showers", "snowfall", "temperature_2m")
                if any(len(hourly[field]) != len(times) for field in fields):
                    raise ProviderError("Open-Meteo returned incomplete hourly data.")
                hours = {}
                for index, timestamp in enumerate(times):
                    values = [hourly[field][index] for field in fields]
                    if any(value is None or not isinstance(value, (float, int)) or not math.isfinite(value) for value in values):
                        continue
                    wind, rain, showers, snow, temperature = values
                    if min(wind, rain, showers, snow) < 0:
                        continue
                    hours[int(timestamp)] = {
                        "wind_mph": wind, "rain_in": (rain + showers) / 25.4,
                        "snow_in": snow / 2.54, "temperature_f": temperature,
                        "forecast_time": datetime.fromtimestamp(timestamp, UTC).isoformat(),
                    }
                results[tuple(point)] = hours
            except (KeyError, TypeError, ValueError, OverflowError) as error:
                raise ProviderError("Open-Meteo returned invalid or incomplete weather data.") from error
        return results

    batches = [coordinates[index:index + 30] for index in range(0, len(coordinates), 30)]
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(fetch_batch, batches))
    return {point: hours for result in results for point, hours in result.items()}
