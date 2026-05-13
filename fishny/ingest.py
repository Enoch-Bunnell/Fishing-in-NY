"""Pull and cache the NY DEC fishing datasets used by the recommender.

This module is the only place that talks to data.ny.gov. Everything downstream
reads from the cached JSON files we leave in ``data/``:

- ``data/waters.json``    — merged lakes + rivers list, deduped, with lat/lon and species.
- ``data/stocking.json``  — historical (last ~2y) + current-season stocking events.
- ``data/meta.json``      — provenance/timestamps for the two caches above.

The pulls are paged in a single request each (``$limit=50000``). At the time
of writing, all five datasets fit comfortably in one page, but if a future
ingest exceeds the page size you'll need to add Socrata's ``$offset`` paging.

Public functions
----------------
- :func:`fetch_waters`        — fresh pull of the two waterbody datasets.
- :func:`fetch_stocking`      — fresh pull of the three stocking datasets.
- :func:`filter_within_box`   — haversine-clip a list of waters to a max-mile cap.
- :func:`ingest_all`          — one-shot helper used by the ``ingest`` CLI command.
- :func:`load_waters`         — read the cached waters list.
- :func:`load_stocking`       — read the cached stocking events.
- :func:`summarize_stocking`  — collapse stocking events into per-waterbody stats.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from typing import Iterable

import requests

from . import config

# Socrata's documented hard cap is 50,000 rows per request. All five datasets
# we use are well under that today, so a single un-paged GET is sufficient.
SOCRATA_LIMIT = 50000


def _socrata(dataset_id: str, params: dict | None = None) -> list[dict]:
    """GET a Socrata resource as JSON. Raises on HTTP error."""
    url = f"{config.SOCRATA_BASE}/{dataset_id}.json"
    q = {"$limit": SOCRATA_LIMIT}
    if params:
        q.update(params)
    r = requests.get(url, params=q, timeout=60)
    r.raise_for_status()
    return r.json()


def _haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in statute miles between two points on Earth."""
    r_miles = 3958.7613
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r_miles * math.asin(math.sqrt(a))


# DEC's data has a couple of stubborn typos in user-visible columns. We fix
# the worst of them here so the report and terminal table read cleanly.
_COUNTY_FIXES = {
    "rensselear": "Rensselaer",
}


def _fix_county(name: str) -> str:
    return _COUNTY_FIXES.get(name.strip().lower(), name.strip())


def _normalize_water(row: dict, kind: str) -> dict | None:
    """Map a raw Socrata row (lake or river) to the common waterbody shape.

    Returns ``None`` if the row is unusable (no name or no coordinates) so the
    caller can simply filter ``None`` out. The two source datasets use
    different column names, so this is also where we paper over that.
    """
    if kind == "lake":
        name = row.get("water")
        species = row.get("fish_speci")
        boat = row.get("boat_launc")
        comments = row.get("comments")
        access = None
        ice = row.get("ice_fishin")
    else:  # river / stream
        name = row.get("name")
        species = row.get("fish_spec")
        boat = None
        comments = row.get("comments")
        access = row.get("public_acc")
        ice = None

    if not name:
        return None
    try:
        lat = float(row["point_y"])
        lon = float(row["point_x"])
    except (KeyError, TypeError, ValueError):
        return None

    return {
        "name": name.strip(),
        "kind": kind,
        "county": _fix_county(row.get("county") or ""),
        "lat": lat,
        "lon": lon,
        "species": species or "",
        "boat_launch": boat or "",
        "public_access": access or "",
        "ice_fishing": ice or "",
        "comments": comments or "",
    }


def fetch_waters() -> list[dict]:
    """Fetch and merge the two DEC waterbody datasets into a single list.

    Each item is a dict with the columns documented in :func:`_normalize_water`,
    keyed by ``name``, ``kind`` (``"lake"`` or ``"river"``), ``county``, ``lat``,
    ``lon``, ``species``, ``boat_launch``, ``public_access``, ``ice_fishing``,
    ``comments``.
    """
    lakes = _socrata(config.DATASET_LAKES)
    rivers = _socrata(config.DATASET_RIVERS)
    out: list[dict] = []
    for row in lakes:
        w = _normalize_water(row, "lake")
        if w:
            out.append(w)
    for row in rivers:
        w = _normalize_water(row, "river")
        if w:
            out.append(w)
    return out


def filter_within_box(waters: list[dict], max_miles: float) -> list[dict]:
    """Keep only waters within ``max_miles`` great-circle distance of the origin.

    Annotates each kept item with ``haversine_miles`` and sorts by it ascending,
    which downstream :mod:`fishny.travel` relies on for its early-stop heuristic.
    """
    keep = []
    for w in waters:
        d = _haversine_miles(config.ORIGIN_LAT, config.ORIGIN_LON, w["lat"], w["lon"])
        if d <= max_miles:
            w = dict(w)
            w["haversine_miles"] = round(d, 1)
            keep.append(w)
    keep.sort(key=lambda x: x["haversine_miles"])
    return keep


def _dedupe_by_name(waters: list[dict]) -> list[dict]:
    """Collapse duplicate access points for the same waterbody.

    DEC's lakes/rivers datasets list multiple access points per waterbody
    (e.g. several "Mohawk River" entries, one per public launch). For our
    purposes the same waterbody in the same county is the same fish + the
    same forecast, so we keep only the access point closest to the origin —
    otherwise the top-N ranking gets crowded with near-duplicates.
    """
    by_key: dict[tuple, dict] = {}
    for w in waters:
        key = (w["name"].lower(), w["county"].lower(), w["kind"])
        existing = by_key.get(key)
        if existing is None or w["haversine_miles"] < existing["haversine_miles"]:
            by_key[key] = w
    return sorted(by_key.values(), key=lambda x: x["haversine_miles"])


def fetch_stocking(min_year: int) -> list[dict]:
    """Fetch stocking events from all three DEC stocking datasets.

    All three datasets use year + month-name granularity (DEC publishes
    "April"/"May" rather than exact dates), so events are anchored to the
    middle of their reported month downstream. Pass ``min_year`` to clip the
    historical pulls; the current-season dataset is always pulled in full.
    """
    out: list[dict] = []

    # Historical actual stockings (trout + non-trout split into two datasets).
    for ds, src in [
        (config.DATASET_STOCKING_HIST, "historical"),
        (config.DATASET_STOCKING_NONTROUT, "non-trout"),
    ]:
        rows = _socrata(ds, {"$where": f"year >= {min_year}"})
        for row in rows:
            out.append(_normalize_stocking(row, source=src))

    # Current-season planned stockings — includes upcoming events that haven't
    # happened yet, which the scoring layer treats as a positive future signal.
    current = _socrata(config.DATASET_STOCKING_CURRENT)
    for row in current:
        out.append(_normalize_stocking(row, source="current"))

    return [s for s in out if s is not None]


_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}


def _normalize_stocking(row: dict, source: str) -> dict | None:
    """Map a raw stocking row to the common shape used by :func:`summarize_stocking`."""
    waterbody = row.get("waterbody")
    if not waterbody:
        return None
    year = row.get("year")
    # The historical dataset uses a "month" column; the current-season uses
    # "date" but populates it with month names like "March". Try both.
    month_name = (row.get("month") or row.get("date") or "").strip().lower()
    month = _MONTHS.get(month_name)
    try:
        year = int(year) if year else None
    except (TypeError, ValueError):
        year = None
    try:
        number = int(float(row.get("number") or 0))
    except (TypeError, ValueError):
        number = 0
    species = row.get("species") or row.get("species_name") or ""
    return {
        "waterbody": waterbody.strip(),
        "county": _fix_county(row.get("county") or ""),
        "town": (row.get("town") or "").strip(),
        "year": year,
        "month": month,
        "number": number,
        "species": species,
        "source": source,
    }


def ingest_all(verbose: bool = True) -> dict:
    """End-to-end ingest: fetch + dedupe + filter + cache. Returns a small summary dict.

    Called by the ``ingest`` CLI subcommand. Safe to re-run; it overwrites the
    cache files in place.
    """
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)

    if verbose:
        print("-> Fetching DEC waterbodies (lakes + rivers)...")
    waters = fetch_waters()
    if verbose:
        print(f"   {len(waters)} waterbodies total")

    if verbose:
        print(f"-> Filtering to within {config.MAX_HAVERSINE_MILES} mi of {config.ORIGIN_NAME}...")
    near = filter_within_box(waters, config.MAX_HAVERSINE_MILES)
    if verbose:
        print(f"   {len(near)} reachable (haversine)")
        print("-> Deduping access points per waterbody...")
    near = _dedupe_by_name(near)
    if verbose:
        print(f"   {len(near)} unique waterbodies")

    # Two years of history is enough to catch repeat-stocking patterns
    # without bloating the cache; older events have negligible weight in
    # :func:`fishny.score.score_stocking` anyway.
    min_year = dt.date.today().year - 2
    if verbose:
        print(f"-> Fetching stocking events from {min_year}...")
    stocking = fetch_stocking(min_year)
    if verbose:
        print(f"   {len(stocking)} stocking events")

    (config.DATA_DIR / "waters.json").write_text(json.dumps(near, indent=2))
    (config.DATA_DIR / "stocking.json").write_text(json.dumps(stocking, indent=2))
    (config.DATA_DIR / "meta.json").write_text(json.dumps({
        "refreshed_at": dt.datetime.utcnow().isoformat() + "Z",
        "waters_total": len(waters),
        "waters_near": len(near),
        "stocking_events": len(stocking),
        "min_year": min_year,
    }, indent=2))
    return {"waters": len(near), "stocking": len(stocking)}


def load_waters() -> list[dict]:
    """Read the cached waters list. Raises ``FileNotFoundError`` if not ingested yet."""
    path = config.DATA_DIR / "waters.json"
    if not path.exists():
        raise FileNotFoundError("No cache yet — run `fishny ingest` first.")
    return json.loads(path.read_text())


def load_stocking() -> list[dict]:
    """Read the cached stocking events. Raises ``FileNotFoundError`` if not ingested yet."""
    path = config.DATA_DIR / "stocking.json"
    if not path.exists():
        raise FileNotFoundError("No cache yet — run `fishny ingest` first.")
    return json.loads(path.read_text())


def summarize_stocking(stocking: Iterable[dict]) -> dict:
    """Collapse stocking events into a per-waterbody summary keyed by lowercase name.

    Each value has::

        {
          "total_recent":         int,            # sum of fish stocked in window
          "events_recent":        int,            # number of stocking events in window
          "most_recent_days":     int | None,     # |days| from today to nearest event
          "most_recent_is_future": bool,          # nearest event is upcoming, not past
          "species":              list[str],      # sorted unique species names
        }

    The window is roughly the last 2 years and the next ~6 months. We use the
    *absolute* day-distance to the nearest event so that an upcoming stocking
    in 3 days reads as just-as-fresh as a recent one — which it is, from the
    fish-being-there standpoint.
    """
    today = dt.date.today()
    summary: dict[str, dict] = {}
    for s in stocking:
        if not s["year"] or not s["month"]:
            continue
        event_date = dt.date(s["year"], s["month"], 15)
        days_ago = (today - event_date).days
        abs_days = abs(days_ago)
        # Trim very-old past and very-far future events: neither should
        # influence today's recommendation.
        if days_ago > 365 * 2 or days_ago < -200:
            continue
        key = s["waterbody"].lower()
        entry = summary.setdefault(key, {
            "total_recent": 0,
            "events_recent": 0,
            "most_recent_days": None,
            "most_recent_is_future": False,
            "species": set(),
        })
        entry["total_recent"] += s["number"]
        entry["events_recent"] += 1
        if s["species"]:
            entry["species"].add(s["species"])
        if entry["most_recent_days"] is None or abs_days < entry["most_recent_days"]:
            entry["most_recent_days"] = abs_days
            entry["most_recent_is_future"] = days_ago < 0
    for v in summary.values():
        v["species"] = sorted(v["species"])
    return summary
