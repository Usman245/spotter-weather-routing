RISK_NAMES = ("Low", "Moderate", "High", "Severe", "No Travel")


def classify_weather(wind_mph, rain_in, snow_in, load_lb):
    if wind_mph >= 55:
        wind = 4
    elif wind_mph >= 45:
        wind = 3
    elif wind_mph >= 35:
        wind = 2
    elif wind_mph >= 25:
        wind = 1
    else:
        wind = 0

    if rain_in > 1:
        rain = 4
    elif rain_in > 0.5:
        rain = 3
    elif rain_in > 0.25:
        rain = 2
    elif rain_in >= 0.1:
        rain = 1
    else:
        rain = 0

    if snow_in > 3:
        snow = 4
    elif snow_in > 2:
        snow = 3
    elif snow_in > 1:
        snow = 2
    elif snow_in >= 0.5:
        snow = 1
    else:
        snow = 0
    if wind_mph >= 45 and load_lb > 30000:
        wind = 4
    elif wind_mph >= 35 and load_lb > 40000:
        wind = max(wind, 3)
    return max(wind, rain, snow)


def summarize(checkpoints, distance_miles, duration_seconds):
    miles = [0.0] * 5
    for current, following in zip(checkpoints, checkpoints[1:]):
        miles[current["risk"]] += following["mile"] - current["mile"]
    return {
        "risk_miles": dict(zip(RISK_NAMES, miles)),
        "average_risk": sum(level * amount for level, amount in enumerate(miles)) / distance_miles,
        "max_risk": max(checkpoint["risk"] for checkpoint in checkpoints),
        "eligible": all(checkpoint["risk"] < 4 for checkpoint in checkpoints),
        "duration_seconds": duration_seconds,
        "distance_miles": distance_miles,
    }


def recommend(routes):
    eligible = [route for route in routes if route["summary"]["eligible"]]
    if not eligible:
        return None
    return min(eligible, key=lambda route: (
        route["summary"]["risk_miles"]["Severe"],
        route["summary"]["risk_miles"]["High"],
        route["summary"]["average_risk"],
        route["summary"]["duration_seconds"],
    ))["id"]
