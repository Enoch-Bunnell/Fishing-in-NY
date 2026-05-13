"""Weather forecast fetcher (Open-Meteo) with on-disk caching.

Why Open-Meteo and not the NWS API
----------------------------------
The NWS forecast API doesn't expose surface barometric pressure at daily
granularity. Pressure (and especially its short-term *trend*) is the single
strongest weather signal for fishing — fish typically feed most aggressively
right before a front, when pressure drops sharply. So we use Open-Meteo,
which exposes hourly ``pressure_msl`` for free with no API key.

Why we aggregate hourly into daily ourselves
--------------------------------------------
Open-Meteo's daily aggregates don't include pressure at all, and their wind /
cloud aggregates are coarser than what we want. Pulling hourly and rolling up
in :func:`_aggregate` lets us derive the morning→evening pressure delta
(which captures "front building during the day") in one place.

Caching
-------
A 3-hour TTL is a balance between freshness (forecasts update roughly hourly
upstream) and politeness to a free public API. Cache files live in
``data/weather_cache/`` keyed by rounded lat/lon.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from statistics import mean

import requests

from . import config

CACHE_DIR = config.DATA_DIR / "weather_cache"
CACHE_TTL_SECONDS = 3 * 3600


def _cache_path(lat: float, lon: float) -> Path:
    """Return the on-disk cache path for a given lat/lon pair.

    Coordinates are rounded to 4 decimal places (~11 m precision), which is
    far tighter than weather varies, but keeps cache keys stable across
    floating-point noise from different waters at "the same" location.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # Filenames must not contain "-" minus signs on Windows reliably across
    # tools, so we substitute "n" for negative coordinates.
    key = f"{lat:.4f}_{lon:.4f}".replace("-", "n")
    return CACHE_DIR / f"{key}.json"


def _aggregate(hourly: dict) -> list[dict]:
    """Roll hourly Open-Meteo data into a list of per-day summary dicts.

    The pressure delta is the difference between the mean afternoon (14–19h
    local) pressure and the mean morning (6–11h) pressure. A negative delta
    means pressure dropped through the day, which empirically correlates with
    a front moving in — usually a good fishing window.
    """
    times = hourly["time"]
    bucket: dict[str, dict[str, list[float]]] = {}
    for i, t in enumerate(times):
        date_str = t[:10]
        d = bucket.setdefault(date_str, {
            "temps": [], "pressures": [], "winds": [],
            "precips": [], "probs": [], "clouds": [],
            "hours": [],
        })
        d["temps"].append(hourly["temperature_2m"][i])
        d["pressures"].append(hourly["pressure_msl"][i])
        d["winds"].append(hourly["wind_speed_10m"][i])
        d["precips"].append(hourly["precipitation"][i])
        # Open-Meteo can return None for prob in some hours; treat as 0.
        d["probs"].append(hourly["precipitation_probability"][i] or 0)
        d["clouds"].append(hourly["cloud_cover"][i])
        d["hours"].append(int(t[11:13]))

    out: list[dict] = []
    for date_str in sorted(bucket):
        d = bucket[date_str]
        morning = [p for p, h in zip(d["pressures"], d["hours"]) if 6 <= h <= 11]
        evening = [p for p, h in zip(d["pressures"], d["hours"]) if 14 <= h <= 19]
        pressure_delta = (mean(evening) - mean(morning)) if (morning and evening) else 0.0
        out.append({
            "date": date_str,
            "temp_max_f": max(d["temps"]),
            "temp_min_f": min(d["temps"]),
            "temp_mean_f": mean(d["temps"]),
            "pressure_mean_hpa": mean(d["pressures"]),
            "pressure_delta_hpa": pressure_delta,
            "wind_max_mph": max(d["winds"]),
            "wind_mean_mph": mean(d["winds"]),
            "precip_total_in": sum(d["precips"]),
            "precip_prob_max": max(d["probs"]),
            "cloud_cover_mean": mean(d["clouds"]),
        })
    return out


def fetch_daily(lat: float, lon: float, days: int = 7) -> list[dict]:
    """Return a list of ``days`` daily forecast dicts for the given coordinates.

    The result is read from the on-disk cache when it exists and is fresher
    than :data:`CACHE_TTL_SECONDS`. Each dict has the keys described in
    :func:`_aggregate` (date, temp_*, pressure_*, wind_*, precip_*, cloud_*).
    """
    cache_file = _cache_path(lat, lon)
    if cache_file.exists() and (time.time() - cache_file.stat().st_mtime) < CACHE_TTL_SECONDS:
        cached = json.loads(cache_file.read_text())
        if len(cached) >= days:
            return cached[:days]

    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "temperature_2m,pressure_msl,cloud_cover,wind_speed_10m,precipitation,precipitation_probability",
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "America/New_York",
        # Always pull the full free-tier 7-day window even if the caller asked
        # for fewer days; the marginal cost is zero and it makes the cache
        # reusable across smaller-window calls.
        "forecast_days": max(days, 7),
    }
    r = requests.get(config.OPEN_METEO_URL, params=params, timeout=30)
    r.raise_for_status()
    daily = _aggregate(r.json()["hourly"])
    cache_file.write_text(json.dumps(daily, indent=2))
    return daily[:days]


def add_pressure_trend(forecast: list[dict]) -> list[dict]:
    """Annotate each day in-place with ``pressure_trend_24h``.

    The 24-hour trend (next-day mean minus today's mean) captures whether a
    front is approaching, departing, or absent — a more useful signal than
    the absolute pressure on any single day. The final day in the window has
    no following day, so it gets ``0.0`` (neutral).
    """
    for i, day in enumerate(forecast):
        if i + 1 < len(forecast):
            day["pressure_trend_24h"] = forecast[i + 1]["pressure_mean_hpa"] - day["pressure_mean_hpa"]
        else:
            day["pressure_trend_24h"] = 0.0
    return forecast
