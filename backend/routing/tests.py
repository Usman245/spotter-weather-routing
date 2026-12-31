import copy
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import requests
from django.core.cache import cache
from django.test import SimpleTestCase

from .providers import METERS_PER_MILE, ProviderError, ProviderUnavailable, fetch_forecasts, forecast_hour, geocode, get_json, get_routes, sample_checkpoints
from .risk import classify_weather, recommend, summarize
from .views import build_plan, validate_request


class RiskTests(SimpleTestCase):
    def test_wind_boundaries(self):
        for wind, expected in [(0, 0), (24.999, 0), (25, 1), (34, 1), (34.999, 1), (35, 2),
                               (44, 2), (44.999, 2), (45, 3), (54, 3), (54.999, 3), (55, 4), (70, 4)]:
            with self.subTest(wind=wind):
                self.assertEqual(classify_weather(wind, 0, 0, 0), expected)

    def test_rain_boundaries(self):
        for rain, expected in [(0, 0), (0.099999, 0), (0.1, 1), (0.249999, 1), (0.25, 1),
                               (0.250001, 2), (0.499999, 2), (0.5, 2), (0.500001, 3),
                               (0.999999, 3), (1, 3), (1.000001, 4)]:
            with self.subTest(rain=rain):
                self.assertEqual(classify_weather(0, rain, 0, 0), expected)

    def test_snow_boundaries(self):
        for snow, expected in [(0, 0), (0.499999, 0), (0.5, 1), (0.999999, 1), (1, 1),
                               (1.000001, 2), (1.999999, 2), (2, 2), (2.000001, 3),
                               (2.999999, 3), (3, 3), (3.000001, 4)]:
            with self.subTest(snow=snow):
                self.assertEqual(classify_weather(0, 0, snow, 0), expected)

    def test_load_boundaries(self):
        cases = [(34.999, 50000, 1), (35, 40000, 2), (35, 40000.01, 3), (44.999, 40000, 2),
                 (44.999, 40001, 3), (45, 30000, 3), (45, 30000.01, 4), (54.999, 30000, 3),
                 (54.999, 30001, 4), (55, 0, 4), (55, 30000, 4), (55, 40000, 4), (55, 80000, 4)]
        for wind, load, expected in cases:
            with self.subTest(wind=wind, load=load):
                self.assertEqual(classify_weather(wind, 0, 0, load), expected)

    def test_worst_condition_wins(self):
        self.assertEqual(classify_weather(25, 0.7, 0.5, 10000), 3)
        self.assertEqual(classify_weather(10, 0.3, 4, 10000), 4)
        self.assertEqual(classify_weather(45, 0, 0, 30001), 4)
        self.assertEqual(classify_weather(0, 1.1, 0, 0), 4)


def candidate(identifier, severe=0, high=0, average=0, seconds=3600, eligible=True):
    return {"id": identifier, "summary": {"risk_miles": {"Severe": severe, "High": high},
            "average_risk": average, "duration_seconds": seconds, "eligible": eligible}}


class RecommendationTests(SimpleTestCase):
    def test_severe_miles_take_priority_over_everything_else(self):
        self.assertEqual(recommend([candidate(1, severe=1), candidate(2, severe=0, high=100, average=2, seconds=90000)]), 2)

    def test_high_miles_break_severe_tie(self):
        self.assertEqual(recommend([candidate(1, severe=2, high=5), candidate(2, severe=2, high=4, average=3, seconds=90000)]), 2)

    def test_average_risk_breaks_high_tie(self):
        self.assertEqual(recommend([candidate(1, high=3, average=1), candidate(2, high=3, average=0.99, seconds=90000)]), 2)

    def test_duration_is_final_tiebreaker(self):
        self.assertEqual(recommend([candidate(1, average=1, seconds=4000), candidate(2, average=1, seconds=3999)]), 2)

    def test_no_rounding_before_comparison(self):
        self.assertEqual(recommend([candidate(1, severe=0.00001), candidate(2, high=200)]), 2)

    def test_no_travel_routes_are_excluded_even_if_faster(self):
        self.assertEqual(recommend([candidate(1, eligible=False, seconds=1), candidate(2, severe=100)]), 2)

    def test_all_blocked_or_empty_has_no_recommendation(self):
        self.assertIsNone(recommend([candidate(1, eligible=False), candidate(2, eligible=False)]))
        self.assertIsNone(recommend([]))

    def test_exact_tie_preserves_api_order(self):
        self.assertEqual(recommend([candidate(3), candidate(1)]), 3)

    def test_mileage_and_average_are_distance_weighted(self):
        points = [{"mile": 0, "risk": 0}, {"mile": 25, "risk": 3}, {"mile": 50, "risk": 2}, {"mile": 55, "risk": 1}]
        summary = summarize(points, 55, 600)
        self.assertEqual(summary["risk_miles"]["Low"], 25)
        self.assertEqual(summary["risk_miles"]["Severe"], 25)
        self.assertEqual(summary["risk_miles"]["High"], 5)
        self.assertAlmostEqual(summary["average_risk"], 85 / 55)
        self.assertAlmostEqual(sum(summary["risk_miles"].values()), 55)

    def test_no_travel_at_destination_blocks_route_without_invented_miles(self):
        summary = summarize([{"mile": 0, "risk": 0}, {"mile": 20, "risk": 4}], 20, 600)
        self.assertFalse(summary["eligible"])
        self.assertEqual(summary["risk_miles"]["No Travel"], 0)
        self.assertEqual(summary["max_risk"], 4)


def road_fixture():
    return {"distance": 55 * METERS_PER_MILE, "duration": 7200,
            "geometry": {"type": "LineString", "coordinates": [[-88, 40], [-87, 40], [-86, 40]]},
            "legs": [{"annotation": {"distance": [25 * METERS_PER_MILE, 30 * METERS_PER_MILE], "duration": [3600, 3600]}}]}


class CheckpointTests(SimpleTestCase):
    def setUp(self):
        self.departure = datetime(2026, 12, 30, 12, tzinfo=UTC)

    def test_sample_spacing_and_endpoint_for_all_options(self):
        for spacing, expected in [(10, [0, 10, 20, 30, 40, 50, 55]), (25, [0, 25, 50, 55]), (50, [0, 50, 55])]:
            with self.subTest(spacing=spacing):
                points = sample_checkpoints(road_fixture(), spacing, self.departure)
                self.assertEqual([round(point["mile"]) for point in points], expected)
                self.assertEqual(points[-1]["coordinates"], [-86, 40])
                self.assertEqual(datetime.fromisoformat(points[-1]["eta"]), self.departure + timedelta(hours=2))

    def test_eta_uses_segment_times_not_uniform_average_speed(self):
        points = sample_checkpoints(road_fixture(), 25, self.departure)
        self.assertEqual(datetime.fromisoformat(points[1]["eta"]), self.departure + timedelta(hours=1))
        self.assertEqual(datetime.fromisoformat(points[2]["eta"]), self.departure + timedelta(seconds=6600))

    def test_exact_multiple_does_not_duplicate_destination(self):
        raw = road_fixture()
        raw["legs"][0]["annotation"]["distance"] = [25 * METERS_PER_MILE] * 2
        points = sample_checkpoints(raw, 25, self.departure)
        self.assertEqual(len(points), 3)

    def test_zero_length_segments_do_not_break_sampling(self):
        raw = road_fixture()
        raw["geometry"]["coordinates"].insert(0, [-88, 40])
        raw["legs"][0]["annotation"]["distance"].insert(0, 0)
        raw["legs"][0]["annotation"]["duration"].insert(0, 0)
        self.assertEqual(len(sample_checkpoints(raw, 25, self.departure)), 4)

    def test_forecast_uses_hour_ending_at_or_after_eta(self):
        self.assertEqual(forecast_hour(self.departure), self.departure)
        self.assertEqual(forecast_hour(self.departure + timedelta(seconds=1)), self.departure + timedelta(hours=1))

    def test_bad_annotations_fail_clearly(self):
        raw = road_fixture()
        raw["legs"][0]["annotation"]["distance"] = [100]
        with self.assertRaises(ProviderError):
            sample_checkpoints(raw, 25, self.departure)


class ProviderTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    @patch("routing.providers.get_json")
    def test_city_queries_are_filtered_to_cities_not_businesses(self, mocked):
        mocked.return_value = {"features": [{
            "properties": {"type": "city", "name": "Chicago", "state": "Illinois", "country": "United States"},
            "geometry": {"coordinates": [-87.6244212, 41.8755616]},
        }]}
        result = geocode("Chicago, IL, USA")
        self.assertEqual(result["name"], "Chicago, Illinois, United States")
        self.assertEqual(mocked.call_args.args[2]["layer"], "city")
        mocked.return_value["features"][0]["properties"]["type"] = "house"
        with self.assertRaisesMessage(ProviderError, "did not return a city"):
            geocode("Chicago, IL, USA")

    @patch("routing.providers.geocode_photon", side_effect=ProviderUnavailable("Photon could not be reached"))
    @patch("routing.providers.get_json")
    def test_falls_back_to_open_meteo_and_matches_state(self, mocked, photon):
        mocked.return_value = {"results": [
            {"name": "Springfield", "admin1": "Missouri", "country": "United States", "country_code": "US",
             "feature_code": "PPLA2", "latitude": 37.2, "longitude": -93.3},
            {"name": "Springfield", "admin1": "Illinois", "country": "United States", "country_code": "US",
             "feature_code": "PPLA", "latitude": 39.8, "longitude": -89.6},
        ]}
        result = geocode("Springfield, IL, USA")
        self.assertEqual(result["coordinates"], [-89.6, 39.8])
        self.assertEqual(result["name"], "Springfield, Illinois, United States")
        mocked.return_value = {"results": []}
        with self.assertRaisesMessage(ProviderError, "No city found"):
            geocode("Nowhere, ZZ")

    @patch("routing.providers.requests.get", side_effect=requests.ConnectionError)
    def test_connection_refused_is_unavailable(self, mocked):
        with self.assertRaises(ProviderUnavailable):
            get_json("Photon geocoding", "https://example.test", {})

    @patch("routing.providers.get_json")
    def test_coordinates_bypass_geocoding(self, mocked):
        self.assertEqual(geocode("41.8755616, -87.6244212")["coordinates"], [-87.6244212, 41.8755616])
        mocked.assert_not_called()

    @patch("routing.providers.requests.get", side_effect=requests.Timeout)
    def test_timeout_has_clear_provider_name(self, mocked):
        with self.assertRaisesMessage(ProviderError, "Weather timed out"):
            get_json("Weather", "https://example.test", {})

    @patch("routing.providers.requests.get")
    def test_cache_avoids_duplicate_http_calls(self, mocked):
        mocked.return_value.json.return_value = {"ok": True}
        self.assertEqual(get_json("Test", "https://example.test", {}), {"ok": True})
        get_json("Test", "https://example.test", {})
        mocked.assert_called_once()

    @patch("routing.providers.request_routes")
    def test_never_pads_missing_routes_with_duplicates(self, mocked):
        mocked.return_value = [road_fixture()]
        with self.assertRaisesMessage(ProviderError, "Only 1 distinct"):
            get_routes([-88, 40], [-86, 40])

    def test_identical_endpoints_are_an_input_error(self):
        with self.assertRaisesMessage(ValueError, "different locations"):
            get_routes([-88, 40], [-88, 40])

    @patch("routing.providers.get_json")
    def test_weather_unit_conversion_includes_showers(self, mocked):
        timestamp = int(datetime(2026, 12, 30, 12, tzinfo=UTC).timestamp())
        mocked.return_value = {"hourly_units": {"wind_speed_10m": "mp/h", "rain": "mm", "showers": "mm", "snowfall": "cm", "temperature_2m": "°F"},
                               "hourly": {"time": [timestamp], "wind_speed_10m": [35], "rain": [2.54], "showers": [2.54], "snowfall": [2.54], "temperature_2m": [30]}}
        departure = datetime.fromtimestamp(timestamp, UTC)
        result = fetch_forecasts([(-88, 40)], departure, departure)[(-88, 40)][timestamp]
        self.assertAlmostEqual(result["rain_in"], 0.2)
        self.assertEqual(result["snow_in"], 1)
        self.assertEqual(result["wind_mph"], 35)
        mocked.return_value["hourly"]["wind_speed_10m"] = [None]
        self.assertEqual(fetch_forecasts([(-88, 40)], departure, departure)[(-88, 40)], {})

    @patch("routing.providers.get_json")
    def test_unexpected_weather_units_are_rejected(self, mocked):
        mocked.return_value = {"hourly": {}, "hourly_units": {"wind_speed_10m": "km/h"}}
        with self.assertRaises(ProviderError):
            fetch_forecasts([(-88, 40)], datetime.now(UTC), datetime.now(UTC))


class ApiTests(SimpleTestCase):
    def payload(self):
        return {"origin": "Chicago, IL", "destination": "Nashville, TN", "departure": (datetime.now(UTC) + timedelta(hours=1)).isoformat(), "load_lb": 35000, "spacing_miles": 25}

    def post(self, data):
        return self.client.post("/api/plan/", json.dumps(data), content_type="application/json")

    def test_validation(self):
        for field, value in [("origin", ""), ("destination", 1), ("spacing_miles", 20), ("spacing_miles", True),
                             ("load_lb", -1), ("load_lb", float("nan")), ("load_lb", True), ("load_lb", "35000"),
                             ("departure", "invalid"), ("departure", "2026-12-30T12:00:00")]:
            with self.subTest(field=field, value=value):
                data = self.payload()
                data[field] = value
                self.assertEqual(self.post(data).status_code, 400)
        self.assertEqual(self.post([]).status_code, 400)

    def test_forecast_date_limits(self):
        for offset in (timedelta(days=-1), timedelta(days=8)):
            data = self.payload()
            data["departure"] = (datetime.now(UTC) + offset).isoformat()
            with self.assertRaises(ValueError):
                validate_request(data)

    def test_malformed_json_and_method(self):
        self.assertEqual(self.client.post("/api/plan/", "{", content_type="application/json").status_code, 400)
        self.assertEqual(self.client.get("/api/plan/").status_code, 405)
        self.assertEqual(self.client.post("/api/plan/", {}).status_code, 415)
        self.assertEqual(self.client.get("/api/health/").json(), {"status": "ok"})

    @patch("routing.views.geocode", side_effect=ProviderError("Photon is unavailable"))
    def test_provider_error_is_json(self, mocked):
        response = self.post(self.payload())
        self.assertEqual(response.status_code, 502)
        self.assertIn("Photon", response.json()["error"])

    @patch("routing.views.fetch_forecasts")
    @patch("routing.views.get_routes")
    @patch("routing.views.geocode")
    def test_end_to_end_eta_weather_and_49_corridor_frames(self, geocode_mock, routes_mock, weather_mock):
        geocode_mock.return_value = {"name": "Test location", "coordinates": [-88, 40]}
        routes_mock.return_value = [copy.deepcopy(road_fixture()) for _ in range(3)]
        payload = self.payload()
        departure = datetime.fromisoformat(payload["departure"])
        start = forecast_hour(departure)

        def weather_fixture(points, departure_arg, latest):
            return {tuple(point): {int((start + timedelta(hours=hour)).timestamp()): {
                "wind_mph": 10 if hour == 0 else 45, "rain_in": 0, "snow_in": 0,
                "temperature_f": 30, "forecast_time": (start + timedelta(hours=hour)).isoformat(),
            } for hour in range(50)} for point in points}

        weather_mock.side_effect = weather_fixture
        response = self.post(payload)
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(len(result["routes"]), 3)
        self.assertEqual(len(result["corridor"][0]["forecast"]), 49)
        self.assertEqual(len(result["corridor_times"]), 49)
        self.assertEqual(result["corridor_times"][0], start.isoformat())
        points = result["routes"][0]["checkpoints"]
        self.assertEqual(points[0]["risk"], 0)
        self.assertEqual(points[1]["risk"], 4)
        self.assertIsNone(result["recommended_route_id"])
        self.assertEqual(result["corridor"][0]["forecast"][0]["risk"], 0)
        self.assertEqual(result["corridor"][0]["forecast"][48]["risk"], 4)
        payload["load_lb"] = 30000
        self.assertEqual(build_plan(payload)["recommended_route_id"], 1)
        weather_mock.return_value = {}
        weather_mock.side_effect = None
        response = self.post(payload)
        self.assertEqual(response.status_code, 502)
        self.assertIn("Weather is missing", response.json()["error"])
