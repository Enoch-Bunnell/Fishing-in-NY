"""Driving time + distance from the configured origin to a waterbody, via OSRM.

Uses the public OSRM demo server at ``router.project-osrm.org``. That
endpoint asks fair-use callers to keep traffic to roughly 1 request per
second; we honour that with a sleep after each uncached call.

Caching strategy
----------------
Each (lat, lon) pair is queried at most once for the lifetime of the cache —
destinations don't move. Results live in ``data/travel_cache.json`` as a flat
mapping of ``"lat,lon"`` keys to ``{"minutes": float, "miles": float}``.
Delete the file to force a re-route (e.g. if you change the origin).

If you outgrow the public demo (a heavily-used personal recommender won't,
but a multi-user deployment might), self-host OSRM and point
:data:`fishny.config.OSRM_URL` at it; the rate-limit sleep below can then
be lowered or removed.
"""

from __future__ import annotations

import json
import time
from typing import Optional

import requests

from . import config

_CACHE_FILE = config.DATA_DIR / "travel_cache.json"
# Module-level cache is loaded lazily on first use and then kept in memory
# for the duration of the process.
_cache: dict[str, dict] | None = None
# OSRM public demo asks for ~1 req/sec fair use. The 1.1s buffer keeps us
# clearly inside that even when the system clock drifts.
_RATE_LIMIT_SLEEP_S = 1.1


def _load_cache() -> dict[str, dict]:
    """Read the on-disk travel cache (lazily, once per process)."""
    global _cache
    if _cache is None:
        if _CACHE_FILE.exists():
            _cache = json.loads(_CACHE_FILE.read_text())
        else:
            _cache = {}
    return _cache


def _save_cache() -> None:
    """Persist the in-memory cache back to disk."""
    if _cache is not None:
        _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_FILE.write_text(json.dumps(_cache, indent=2))


def _key(lat: float, lon: float) -> str:
    """Stable cache key for a destination."""
    return f"{lat:.4f},{lon:.4f}"


def travel(lat: float, lon: float) -> Optional[dict]:
    """Return ``{"minutes": float, "miles": float}`` from the origin to (lat, lon).

    Returns ``None`` if OSRM can't route to the destination (e.g. it's on an
    island with no road connection in the OSM road network). Cached after
    the first successful call.
    """
    cache = _load_cache()
    key = _key(lat, lon)
    if key in cache:
        return cache[key]

    # OSRM expects coordinates as lon,lat — easy to get backwards.
    url = (
        f"{config.OSRM_URL}/"
        f"{config.ORIGIN_LON},{config.ORIGIN_LAT};{lon},{lat}"
        f"?overview=false"
    )
    try:
        r = requests.get(url, timeout=20)
        r.raise_for_status()
        data = r.json()
        if data.get("code") != "Ok" or not data.get("routes"):
            return None
        route = data["routes"][0]
        result = {
            "minutes": route["duration"] / 60.0,
            "miles": route["distance"] / 1609.344,
        }
        cache[key] = result
        _save_cache()
        time.sleep(_RATE_LIMIT_SLEEP_S)
        return result
    except requests.RequestException:
        return None


def populate(waters: list[dict], max_minutes: float, verbose: bool = True) -> list[dict]:
    """Annotate each water with driving time and filter to within ``max_minutes``.

    Two efficiency tricks save a lot of OSRM calls on first run:

    1. **Haversine pre-filter.** A water that's straight-line farther away
       than the drive cap could possibly cover (at ~50 mph average highway
       speed, 1.5x slack for routing detours) is skipped without a network
       call — a haversine check in microseconds beats waiting on OSRM at
       1 req/sec.
    2. **Early stop.** Inputs are assumed to be sorted by haversine ascending
       (the ingest layer guarantees this). After ~15 consecutive over-cap
       results, the rest are almost certainly also over-cap, so we bail out.

    Returns the input list filtered down to reachable waters, with each
    surviving dict given ``drive_minutes`` and ``drive_miles`` keys.
    """
    estimated_max_miles = (max_minutes / 60.0) * 50.0 * 1.5
    candidates = [w for w in waters if w.get("haversine_miles", 999) <= estimated_max_miles]
    if verbose:
        print(
            f"   haversine pre-filter ({estimated_max_miles:.0f} mi cap): "
            f"{len(candidates)} of {len(waters)} candidates"
        )

    out = []
    misses = 0
    for i, w in enumerate(candidates):
        cache = _load_cache()
        key = _key(w["lat"], w["lon"])
        cached = key in cache
        t = travel(w["lat"], w["lon"])
        if t is None:
            continue
        if verbose and not cached:
            print(f"   [{i+1}/{len(candidates)}] {w['name']}: {t['minutes']:.0f} min")
        ww = dict(w)
        ww["drive_minutes"] = t["minutes"]
        ww["drive_miles"] = t["miles"]
        if t["minutes"] <= max_minutes:
            out.append(ww)
            misses = 0
        else:
            misses += 1
            if misses >= 15:
                if verbose:
                    print(f"   ...stopping early after {misses} consecutive over-cap.")
                break
    return out
