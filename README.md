# Weather-Aware Truck Routing

React + Django app that compares three road routes for a truck and recommends the safest one based on weather at the truck's arrival time, load weight and travel time.

**Live app:** https://spotter-weather-routing-kjr0.onrender.com (free tier: the first request after idle can take ~50 s to wake up) · **Walkthrough:** _add your Loom link here_

## Features

- Inputs: origin, destination, departure date/time, load weight (lb) and checkpoint spacing (10 / 25 / 50 miles).
- Three route options from OSRM.
- Weather sampled at each checkpoint for the **hour the truck is expected to arrive there**.
- Risk classification using the assessment's wind/rain/snow thresholds and load rules.
- Recommendation by: fewest Severe miles → fewest High miles → lowest average risk → shortest travel time.
- Map with all routes, risk-colored checkpoints, ETAs and route summaries (tooltips and popups).
- Corridor weather heatmap across all three routes with a 0–48 hour forecast slider.

## Tech and data sources

| Part | Used |
| --- | --- |
| Frontend | React 19, Vite, Leaflet 1.9 (CDN), OpenStreetMap tiles |
| Backend | Django 6 (Python 3.12+), `requests` |
| Routing | [OSRM](https://project-osrm.org/) public server |
| Geocoding | [Photon](https://photon.komoot.io/) (OpenStreetMap), falling back to [Open-Meteo geocoding](https://open-meteo.com/en/docs/geocoding-api) |
| Weather | [Open-Meteo](https://open-meteo.com/) hourly forecast |

No API keys or database are needed. Configuration (Django secret key, provider URLs) is read from environment variables, or from `backend/.env` locally.

## Run locally

```bash
# Backend (from the project root)
python -m venv .venv
.venv/Scripts/pip install -r backend/requirements.txt      # macOS/Linux: .venv/bin/pip
cp backend/.env.example backend/.env                       # then set DJANGO_SECRET_KEY
.venv/Scripts/python backend/manage.py runserver 127.0.0.1:8000

# Frontend (second terminal)
cd frontend
npm ci
npm run dev
```

Open http://localhost:5173. Vite proxies `/api` to Django on port 8000.

## Deploy

The `Dockerfile` builds the React app and serves it from Django (WhiteNoise + Gunicorn), so the whole app is one service.

- **Render:** create a new Blueprint from this repo. `render.yaml` sets everything up.
- **Any Docker host:** `docker build -t spotter . && docker run -p 8000:8000 -e DJANGO_SECRET_KEY=change-me -e DJANGO_ALLOWED_HOSTS=your-domain spotter`

| Variable | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Required when `DJANGO_DEBUG` is not `true` (Render generates one) |
| `DJANGO_DEBUG` | `false` in production (the Dockerfile sets this) |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hostnames (added automatically on Render) |
| `OSRM_URL`, `PHOTON_URL`, `GEOCODING_URL`, `WEATHER_URL` | Optional: point to other provider instances |

## How it works

1. **Geocoding.** City names go to Photon. Photon refuses connections from some cloud hosts (including Render), so if it can't be reached the app uses Open-Meteo's geocoder and picks the result matching the state/country you typed. `latitude, longitude` input skips geocoding.
2. **Routes.** OSRM is asked for alternatives. The public server often returns fewer than three, so the app then requests routes through a waypoint on each side of the direct line. Duplicate routes and detours longer than 2.5× the main route are rejected. These routes are labeled "via detour" in the UI.
3. **Checkpoints.** Points are placed every 10/25/50 road miles, plus the origin and destination. Each checkpoint's ETA uses OSRM's per-segment travel times, so slow and fast stretches are reflected rather than one average speed.
4. **Weather.** One batched Open-Meteo request per 30 points. Each checkpoint uses the forecast hour that covers its ETA.
5. **Risk.** Each condition is classified, the load rules adjust wind risk, and the **worst** condition is the checkpoint's risk.
6. **Summary.** Each checkpoint's risk applies to the road up to the next checkpoint. That gives miles per risk level and a distance-weighted average risk (Low 0 … No Travel 4).
7. **Recommendation.** Routes with any No Travel checkpoint are excluded. The rest are compared by the tuple `(Severe miles, High miles, average risk, travel time)`.
8. **Heatmap.** The same response includes 49 hourly forecast frames (0–48 h) for every checkpoint on all three routes. The slider only recolors existing map layers, so moving it makes no network requests and does not rebuild the map.

## Risk rules and assumptions

| Condition | Low | Moderate | High | Severe | No Travel |
| --- | --- | --- | --- | --- | --- |
| Wind (mph) | < 25 | 25 – < 35 | 35 – < 45 | 45 – < 55 | ≥ 55 |
| Rain (in/hr) | < 0.10 | 0.10 – 0.25 | > 0.25 – 0.50 | > 0.50 – 1.00 | > 1.00 |
| Snow (in/hr) | < 0.5 | 0.5 – 1.0 | > 1.0 – 2.0 | > 2.0 – 3.0 | > 3.0 |

Load rules: wind ≥ 55 mph is No Travel for any load. Wind 45–54 mph with load > 30,000 lb is No Travel. Wind 35–44 mph with load > 40,000 lb is Severe.

Where the spec leaves room, these are the choices made:

- **Shared endpoints** in the rain/snow table (e.g. 0.25 appears in two bands) belong to the lower band. This keeps the spec's `> 1.00` and `> 3.0` No Travel cutoffs exact.
- **Load thresholds are strict:** exactly 30,000 or 40,000 lb does not trigger a rule.
- **No Travel routes are never recommended.** If all three contain No Travel, none is recommended and the UI says so.
- **Wind** is Open-Meteo's 10 m sustained wind (not gusts). **Rain** is `rain + showers`. Units are converted to inches before classification.
- **Forecast hour:** Open-Meteo precipitation covers the hour ending at each timestamp, so an ETA of 12:20 uses the 13:00 value (12:00–13:00).
- **Departure** must be within the next 7 days so the whole trip stays within forecast coverage.
- **Routing uses OSRM's car profile.** It does not apply truck restrictions (height, weight limits, hazmat); load weight is used only for the risk rules. Stops and hours-of-service breaks are not modeled.

## Tests

```bash
.venv/Scripts/python backend/manage.py test routing
cd frontend && npm run lint && npm run build
```

The 36 backend tests cover every threshold boundary, the load rules, worst-condition aggregation, each recommendation tie-breaker, No Travel exclusion, distance-weighted risk miles, checkpoint spacing and ETAs, unit conversion, provider errors, request validation and a full API run with mocked providers. They make no external calls.

## API

`POST /api/plan/`

```json
{
  "origin": "Chicago, IL, USA",
  "destination": "Nashville, TN, USA",
  "departure": "2026-12-31T15:00:00Z",
  "load_lb": 35000,
  "spacing_miles": 25
}
```

It returns `routes` (GeoJSON geometry, checkpoints with ETA, weather and risk 0–4, and a summary), `recommended_route_id` (or `null`), `corridor` (49 hourly frames per point) and `corridor_times`. Errors return `{"error": "..."}` with status 400 (bad input) or 502 (provider failure). `GET /api/health/` returns `{"status": "ok"}`.

## Project layout

```text
backend/routing/risk.py       Risk classification, route summary, recommendation
backend/routing/providers.py  Geocoding, routing, checkpoint sampling, weather
backend/routing/views.py      Validation and API response
backend/routing/tests.py      Tests
frontend/src/App.jsx          Form, route cards, slider, checkpoint table
frontend/src/RouteMap.jsx     Leaflet map and corridor heatmap
frontend/src/format.js        Colors and formatting
```
